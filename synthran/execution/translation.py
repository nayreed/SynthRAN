"""Read-only UPF conntrack attestation for one exact MQTT socket tuple."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import ipaddress
import json
import re
import subprocess
from typing import Any
from pathlib import Path

_FIELDS = re.compile(r"\b(src|dst|sport|dport)=([^\s]+)")
_ORDER = ("src", "dst", "sport", "dport")


def _tuple(block: dict[str, str]) -> dict[str, list[Any]]:
    source = str(ipaddress.ip_address(block["src"]))
    destination = str(ipaddress.ip_address(block["dst"]))
    sport = int(block["sport"])
    dport = int(block["dport"])
    if not 1 <= sport <= 65535 or not 1 <= dport <= 65535:
        raise ValueError("conntrack tuple contains an invalid port")
    return {"source": [source, sport], "destination": [destination, dport]}


def parse_conntrack_line(line: str) -> dict[str, Any] | None:
    """Normalize the original and reply tuples from one TCP conntrack row."""

    prefix = line.split("src=", 1)[0].split()
    if "tcp" not in prefix:
        return None
    fields = _FIELDS.findall(line)
    if len(fields) < 8:
        return None
    first, second = fields[:4], fields[4:8]
    if (
        tuple(key for key, _ in first) != _ORDER
        or tuple(key for key, _ in second) != _ORDER
    ):
        return None
    try:
        original = _tuple(dict(first))
        reply = _tuple(dict(second))
    except (KeyError, TypeError, ValueError):
        return None
    return {"original": original, "reply": reply}


def matching_translations(lines, source, destination):
    matches = []
    for line in lines:
        parsed = parse_conntrack_line(line)
        if (
            parsed
            and parsed["original"]["source"] == source
            and parsed["original"]["destination"] == destination
        ):
            matches.append(
                {
                    **parsed,
                    "line": line,
                    "line_sha256": hashlib.sha256(line.encode()).hexdigest(),
                }
            )
    return matches


def _run(argv):
    return subprocess.run(argv, text=True, capture_output=True, check=False)


def _containerd_task_pid(container_id: str, *, ctr="ctr") -> int | None:
    """Resolve one pinned Kubernetes container ID to its live containerd task PID."""

    prefix = "containerd://"
    if not isinstance(container_id, str) or not container_id.startswith(prefix):
        return None
    task_id = container_id[len(prefix) :]
    if not task_id:
        return None
    result = _run([ctr, "-n", "k8s.io", "tasks", "list"])
    if result.returncode:
        return None
    matches = []
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0] == task_id and fields[1].isdigit():
            matches.append(int(fields[1]))
    return matches[0] if len(matches) == 1 else None


def _conntrack_view(
    namespace: str,
    pod: str,
    container: dict[str, Any],
    *,
    kubectl="kubectl",
    ctr="ctr",
    nsenter="nsenter",
    conntrack="conntrack",
) -> tuple[list[str], dict[str, Any]] | None:
    """Read conntrack from the pinned UPF network namespace.

    Prefer the in-container procfs view. Some UPF images do not expose the
    conntrack proc entries even though their network namespace owns the NAT
    state; for containerd-backed pods, fall back to the exact pinned task PID's
    /proc/<pid>/net view on the Kubernetes node.
    """

    command = [
        kubectl,
        "exec",
        "-n",
        namespace,
        pod,
        "-c",
        container["name"],
        "--",
        "sh",
        "-c",
        "cat /proc/net/nf_conntrack 2>/dev/null || cat /proc/net/ip_conntrack 2>/dev/null",
    ]
    result = _run(command)
    if result.returncode == 0:
        return result.stdout.splitlines(), {"capture_method": "kubectl_exec_proc"}

    pid = _containerd_task_pid(str(container.get("container_id", "")), ctr=ctr)
    if pid is None:
        return None
    for name in ("nf_conntrack", "ip_conntrack"):
        result = _run(["cat", f"/proc/{pid}/net/{name}"])
        if result.returncode == 0:
            return result.stdout.splitlines(), {
                "capture_method": "containerd_task_proc",
                "task_pid": pid,
            }

    try:
        result = _run(
            [
                nsenter,
                "-t",
                str(pid),
                "-n",
                conntrack,
                "-L",
                "-p",
                "tcp",
                "-o",
                "extended",
            ]
        )
    except OSError:
        return None
    if result.returncode == 0:
        return result.stdout.splitlines(), {
            "capture_method": "containerd_task_netlink",
            "task_pid": pid,
        }
    return None


def _upf_pods(core: str, document: dict[str, Any]) -> list[dict[str, Any]]:
    selected = []
    for pod in document.get("items", []):
        metadata = pod.get("metadata", {}) or {}
        labels = metadata.get("labels", {}) or {}
        name = str(metadata.get("name", ""))
        if str((pod.get("status", {}) or {}).get("phase", "")) != "Running":
            continue
        if core == "open5gs":
            match = str(labels.get("nf", "")).lower() == "upf"
        elif core == "free5gc":
            identity = " ".join(
                [name, *[str(value) for value in labels.values()]]
            ).lower()
            match = "upf" in identity
        elif core == "oai":
            match = str(labels.get("app.kubernetes.io/name", "")).lower() == "oai-upf"
        else:
            match = False
        if match:
            selected.append(pod)
    return selected


def seal(document, field):
    document[field] = (
        "sha256:"
        + hashlib.sha256(
            json.dumps(
                {key: value for key, value in document.items() if key != field},
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
            ).encode()
        ).hexdigest()
    )
    return document


def check_seal(document, field):
    unsigned = {key: value for key, value in document.items() if key != field}
    if document.get(field) != seal(unsigned, field)[field]:
        raise ValueError(f"{field} integrity check failed")


def timestamp(value):
    try:
        result = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        if result.tzinfo is None:
            raise ValueError("timezone missing")
        return result
    except (TypeError, ValueError, AttributeError) as exc:
        raise ValueError("invalid translation timestamp") from exc


def _json(argv):
    result = _run(argv)
    if result.returncode:
        raise RuntimeError(
            "cannot read selected core runtime: " + result.stderr.strip()
        )
    return json.loads(result.stdout)


def _check_cluster(context, kubectl):
    record = _json(
        [
            kubectl,
            "get",
            "configmap",
            "synthran-deployment-identity",
            "-n",
            context["namespace"],
            "-o",
            "json",
        ]
    )
    manifest = json.loads(record.get("data", {}).get("manifest.json", "{}"))
    configuration_hash = manifest.get(
        "configuration_hash", manifest.get("deployment_hash")
    )
    if configuration_hash != context["configuration_hash"]:
        raise ValueError("UPF cluster differs from the accepted configuration")


def _identity(pod):
    metadata = pod.get("metadata", {})
    statuses = pod.get("status", {}).get("containerStatuses", [])
    containers = [
        {"name": row["name"], "container_id": row["containerID"]}
        for row in statuses
        if row.get("ready") is True
        and row.get("state", {}).get("running") is not None
        and row.get("containerID")
    ]
    if not metadata.get("uid") or not containers:
        raise ValueError("selected UPF has no ready, pinned runtime identity")
    return {
        "pod": metadata["name"],
        "pod_uid": metadata["uid"],
        "containers": containers,
    }


def prepare(context, path_id, *, kubectl="kubectl"):
    """Pin the UPF incarnations independently, before starting the publisher."""
    fields = (
        "operation_id",
        "deployment_hash",
        "configuration_hash",
        "path_plan_hash",
        "core",
        "namespace",
    )
    if any(not isinstance(context.get(key), str) or not context[key] for key in fields):
        raise ValueError("translation context is incomplete")
    if context["core"] not in {"open5gs", "free5gc", "oai"}:
        raise ValueError("unsupported translation core")
    _check_cluster(context, kubectl)
    pods = _upf_pods(
        context["core"],
        _json([kubectl, "get", "pods", "-n", context["namespace"], "-o", "json"]),
    )
    if not pods:
        raise ValueError("no running selected-core UPF pod is visible")
    return seal(
        {
            "schema_version": 1,
            **context,
            "path_id": path_id,
            "pods": [_identity(pod) for pod in pods],
            "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        },
        "authority_hash",
    )


def attest(
    authority,
    session,
    *,
    kubectl="kubectl",
    ctr="ctr",
    nsenter="nsenter",
    conntrack="conntrack",
):
    """Read exactly the pinned UPF namespaces during this publisher session."""
    check_seal(authority, "authority_hash")
    if authority.get("schema_version") != 1 or not authority.get("pods"):
        raise ValueError("unsupported or empty UPF authority")
    observed = timestamp(authority.get("observed_at"))
    if not 0 <= (dt.datetime.now(dt.timezone.utc) - observed).total_seconds() <= 120:
        raise ValueError("UPF authority is stale or in the future")
    if (
        session.get("path_id") != authority["path_id"]
        or not session.get("run_id")
        or not session.get("client_id")
    ):
        raise ValueError("publisher session differs from UPF authority")
    _check_cluster(authority, kubectl)
    matches = []
    for expected in authority["pods"]:
        command = [
            kubectl,
            "get",
            "pod",
            "-n",
            authority["namespace"],
            expected["pod"],
            "-o",
            "json",
        ]
        if _identity(_json(command)) != expected:
            raise ValueError("selected UPF incarnation changed before capture")
        readable = False
        for container in expected["containers"]:
            view = _conntrack_view(
                authority["namespace"],
                expected["pod"],
                container,
                kubectl=kubectl,
                ctr=ctr,
                nsenter=nsenter,
                conntrack=conntrack,
            )
            if view is None:
                continue
            lines, capture = view
            readable = True
            for match in matching_translations(
                lines, session["socket_source"], session["socket_peer"]
            ):
                matches.append(
                    {
                        "pod": expected["pod"],
                        "pod_uid": expected["pod_uid"],
                        "container": container["name"],
                        "container_id": container["container_id"],
                        **capture,
                        **match,
                    }
                )
            break
        if not readable:
            raise ValueError("selected UPF conntrack view is unavailable")
        if _identity(_json(command)) != expected:
            raise ValueError("selected UPF incarnation changed during capture")
    _check_cluster(authority, kubectl)
    if len(matches) != 1:
        raise ValueError(
            f"expected exactly one UPF conntrack translation, found {len(matches)}"
        )
    return seal(
        {
            "schema_version": 2,
            "kind": "netfilter_conntrack",
            **{
                key: authority[key]
                for key in (
                    "operation_id",
                    "deployment_hash",
                    "configuration_hash",
                    "path_plan_hash",
                    "core",
                    "namespace",
                    "path_id",
                    "authority_hash",
                )
            },
            "run_id": session["run_id"],
            "client_id": session["client_id"],
            **matches[0],
            "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        },
        "translation_hash",
    )


def validate_translation(record, authority, context, path, session, ended_at):
    """Validate retained evidence against independent operation/session authority."""
    if not isinstance(authority, dict) or not isinstance(context, dict):
        raise ValueError("translation lacks independent operation authority")
    check_seal(authority, "authority_hash")
    check_seal(record, "translation_hash")
    if authority.get("schema_version") != 1 or not authority.get("pods"):
        raise ValueError("unsupported or empty UPF authority")
    if record.get("schema_version") != 2 or record.get("kind") != "netfilter_conntrack":
        raise ValueError("unsupported UPF translation evidence")
    for field in (
        "operation_id",
        "deployment_hash",
        "configuration_hash",
        "path_plan_hash",
        "core",
        "namespace",
    ):
        if (
            not context.get(field)
            or authority.get(field) != context[field]
            or record.get(field) != context[field]
        ):
            raise ValueError(f"translation {field} differs from operation authority")
    if (
        record.get("authority_hash") != authority["authority_hash"]
        or authority.get("path_id") != path["path_id"]
        or record.get("path_id") != path["path_id"]
    ):
        raise ValueError("translation belongs to another path authority")
    for field in ("run_id", "client_id"):
        if not session.get(field) or record.get(field) != session[field]:
            raise ValueError("translation belongs to another publisher session")
    expected = [
        pod
        for pod in authority["pods"]
        if pod["pod"] == record.get("pod") and pod["pod_uid"] == record.get("pod_uid")
    ]
    if (
        len(expected) != 1
        or {"name": record.get("container"), "container_id": record.get("container_id")}
        not in expected[0]["containers"]
    ):
        raise ValueError("translation came from an unpinned UPF runtime")
    captured = timestamp(record.get("observed_at"))
    age = (captured - timestamp(authority.get("observed_at"))).total_seconds()
    try:
        started = dt.datetime.fromtimestamp(
            session["anchor_epoch_ns"] / 1e9, dt.timezone.utc
        )
    except (KeyError, TypeError, ValueError, OverflowError) as exc:
        raise ValueError("publisher session has no valid start timestamp") from exc
    if not 0 <= age <= 120 or not started <= captured <= timestamp(ended_at):
        raise ValueError("translation was not captured during this publisher session")
    line = record.get("line")
    if not isinstance(line, str) or hashlib.sha256(
        line.encode()
    ).hexdigest() != record.get("line_sha256"):
        raise ValueError("conntrack row integrity check failed")
    parsed = parse_conntrack_line(line)
    if parsed is None or any(
        parsed[key] != record.get(key) for key in ("original", "reply")
    ):
        raise ValueError("translation tuples differ from retained conntrack row")


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    preparation = sub.add_parser("prepare")
    preparation.add_argument("--context-json", required=True)
    preparation.add_argument("--path-id", required=True)
    capture = sub.add_parser("attest")
    capture.add_argument("--authority", required=True)
    capture.add_argument("--session-json", required=True)
    for command in (preparation, capture):
        command.add_argument("--kubectl", default="kubectl")
    capture.add_argument("--ctr", default="ctr")
    capture.add_argument("--nsenter", default="nsenter")
    capture.add_argument("--conntrack", default="conntrack")
    args = parser.parse_args(argv)
    if args.action == "prepare":
        result = prepare(
            json.loads(args.context_json), args.path_id, kubectl=args.kubectl
        )
    else:
        result = attest(
            json.loads(Path(args.authority).read_text(encoding="utf-8")),
            json.loads(args.session_json),
            kubectl=args.kubectl,
            ctr=args.ctr,
            nsenter=args.nsenter,
            conntrack=args.conntrack,
        )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
