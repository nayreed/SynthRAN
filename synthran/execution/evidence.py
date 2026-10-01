"""Correlate reader events with the actual publisher and N6 MQTT receipt."""

import re
from synthran.execution.authority import check_hash
from synthran.execution.translation import validate_translation

_CONNECTION = re.compile(r"New client connected from (\S+):(\d+) as (\S+) ")


def _remote_source(
    path, session, observed_peers, translations, authority, context, ended_at
):
    """Resolve direct or independently attested translated broker source identity."""

    if not observed_peers:
        raise ValueError("N6 broker did not observe the publisher connection")
    source = session["socket_source"]
    if all(peer == source for peer in observed_peers):
        return source, "direct"

    translation = (translations or {}).get(path["path_id"])
    if not isinstance(translation, dict):
        raise ValueError(
            "translated N6 source has no independent UPF translation evidence"
        )
    validate_translation(translation, authority, context, path, session, ended_at)

    original = translation.get("original")
    reply = translation.get("reply")
    if not isinstance(original, dict) or not isinstance(reply, dict):
        raise ValueError("UPF translation evidence is incomplete")
    expected_peer = [path["destination"]["address"], path["destination"]["port"]]
    if original.get("source") != source or original.get("destination") != expected_peer:
        raise ValueError(
            "UPF translation original tuple differs from the publisher socket"
        )
    if reply.get("source") != expected_peer:
        raise ValueError(
            "UPF translation reply tuple differs from the declared N6 endpoint"
        )
    translated = reply.get("destination")
    if not isinstance(translated, list) or len(translated) != 2:
        raise ValueError("UPF translation evidence has no translated source tuple")
    if any(peer != translated for peer in observed_peers):
        raise ValueError(
            "broker-observed source differs from the attested UPF translation"
        )
    return translated, "netfilter_conntrack"


def attest_delivery(
    plan,
    events,
    publishers,
    receipts,
    connections,
    routes,
    translations=None,
    *,
    translation_authorities=None,
    translation_context=None,
):
    """Reject incomplete lineage; local source binding alone is never acceptance."""

    check_hash(plan, "path_plan_hash")
    if translation_context is not None:
        for field in ("deployment_hash", "path_plan_hash"):
            if translation_context.get(field) != plan[field]:
                raise ValueError("translation context differs from selected path plan")
    path_by_reader = {}
    for path in plan["paths"]:
        for reader in path["reader_ids"]:
            if reader in path_by_reader:
                raise ValueError("reader has ambiguous service paths")
            path_by_reader[reader] = path
    sessions = {}
    session_ends = {}
    published = {}
    for row in publishers:
        if row.get("record_type") == "session":
            if row["path_id"] in sessions:
                raise ValueError("multiple publisher sessions claim the same path")
            sessions[row["path_id"]] = row
        elif row.get("record_type") == "publish":
            if row["event_id"] in published:
                raise ValueError("multiple publishers claim the same event")
            published[row["event_id"]] = row
        elif row.get("record_type") == "session_failure":
            raise ValueError("publisher failed")
        elif row.get("record_type") == "session_end":
            if row["run_id"] in session_ends:
                raise ValueError("duplicate publisher session end")
            session_ends[row["run_id"]] = row.get("ended_utc")
    peers = {}
    for match in _CONNECTION.finditer(connections):
        address, port, client = match.groups()
        peers.setdefault(client, []).append([address, int(port)])
    received = {}
    for row in receipts:
        if row.get("record_type") == "receipt" and not row.get("retained"):
            received.setdefault(row["event_id"], []).append(row)
    if not events:
        raise ValueError("no decoded events; delivery cannot be proven")
    verified_paths = set()
    lineage = []
    for event in events:
        path = path_by_reader.get(event.get("reader_id"))
        if path is None:
            raise ValueError("event has no resolved reader path")
        path_id = path["path_id"]
        session = sessions.get(path_id)
        if not session or session.get("bind_address") != path["source"]["address"]:
            raise ValueError("missing or mismatched publisher session")
        source = session.get("socket_source")
        if (
            not source
            or source[0] != path["source"]["address"]
            or session.get("socket_peer")
            != [path["destination"]["address"], path["destination"]["port"]]
        ):
            raise ValueError("publisher socket does not match the selected path")
        remote_source, translation_kind = _remote_source(
            path,
            session,
            peers.get(session.get("client_id"), []),
            translations,
            (translation_authorities or {}).get(path_id),
            translation_context,
            session_ends.get(session.get("run_id")),
        )
        evidence = routes.get(path_id, {})
        if evidence.get("path") != path or evidence.get("status") != "active":
            raise ValueError("missing activated path evidence")
        for label in ("after", "post_publish"):
            rows = evidence.get(label, {}).get("route", [])
            if len(rows) != 1 or rows[0].get("dev") != path["source"]["interface"]:
                raise ValueError(
                    "selected UE route was not verified before and after publication"
                )
        pub = published.get(event["event_id"], {})
        if (
            pub.get("path_id") != path_id
            or pub.get("reader_id") != event["reader_id"]
            or pub.get("payload_sha256") != event["payload_sha256"]
            or pub.get("run_id") != session.get("run_id")
            or pub.get("accepted") is not True
        ):
            raise ValueError("event publisher lineage is incomplete")
        matches = [
            r
            for r in received.get(event["event_id"], [])
            if r.get("payload_sha256") == event["payload_sha256"]
            and r.get("topic") == event["topic"]
            and r.get("device") == event["device"]
        ]
        if not matches:
            raise ValueError("event has no matching remote MQTT receipt")
        verified_paths.add(path_id)
        lineage.append(
            {
                "event_id": event["event_id"],
                "device_id": event["device"],
                "reader_id": event["reader_id"],
                "ue_device": path["ue_device"],
                "session_ref": path["session_ref"],
                "path_id": path_id,
                "client_id": session["client_id"],
                "publisher_source": source,
                "remote_source": remote_source,
                "translation_kind": translation_kind,
                "translation_hash": translations[path_id]["translation_hash"]
                if translation_kind == "netfilter_conntrack"
                else None,
                "payload_sha256": event["payload_sha256"],
                "receipt_count": len(matches),
            }
        )
    return {
        "schema_version": 1,
        "status": "verified-delivery",
        "path_plan_hash": plan["path_plan_hash"],
        "deployment_hash": plan["deployment_hash"],
        "composition_hash": plan["composition_hash"],
        "execution_hash": plan["execution_hash"],
        "service_hash": plan["service_hash"],
        "lineage": lineage,
        "verified_paths": sorted(verified_paths),
        "idle_paths": sorted(
            p["path_id"] for p in plan["paths"] if p["path_id"] not in verified_paths
        ),
        "claim_boundary": "Correlated application delivery, UE interface selection and direct/attested N6 source identity; no RF or latency claim.",
    }
