#!/usr/bin/env python3
"""Contract checks for fresh live Cellular Ambient-IoT Reader execution."""

from __future__ import annotations

from copy import deepcopy
from synthran.deployment_state import content_hash

from synthran.execution.readers import (
    build_path_expectation,
    resolve_live_reader_executions,
)


def expect_failure(action, fragment):
    try:
        action()
    except ValueError as exc:
        assert fragment in str(exc), exc
    else:
        raise AssertionError(f"expected failure containing {fragment!r}")


def resolved_readers(shared=False):
    readers = [
        {
            "reader_id": "reader-0",
            "ambient_iot": {"reader_id": "reader-0", "model_reader_id": 0},
            "cellular": {
                "ue": {"device": "qhat01", "index": 1, "imsi": "001010000000001"},
                "session": {
                    "session_ref": "qhat01/primary",
                    "pdu_session_id": None,
                    "slice": "slice1",
                    "sst": "1",
                    "sd": "EMPTY",
                    "dnn": "internet",
                },
                "placement": {"host": "qhat01"},
                "transport_contract": {
                    "interface": "wwan0",
                    "mode": "mbim",
                    "mbim_session": 0,
                },
            },
        },
        {
            "reader_id": "reader-1",
            "ambient_iot": {"reader_id": "reader-1", "model_reader_id": 1},
            "cellular": {
                "ue": {
                    "device": "qhat01" if shared else "uesim02",
                    "index": 1 if shared else 2,
                    "imsi": "001010000000001" if shared else "001010000000002",
                },
                "session": {
                    "session_ref": "qhat01/primary" if shared else "uesim02/primary",
                    "pdu_session_id": None,
                    "slice": "slice1" if shared else "slice2",
                    "sst": "1",
                    "sd": "EMPTY" if shared else "100000",
                    "dnn": "internet" if shared else "streaming",
                },
                "placement": {"host": "qhat01"}
                if shared
                else {
                    "namespace": "oai",
                    "pod_name_prefix": "oai-nr-ue2-",
                    "pod_labels": {"app": "oai-nr-ue2"},
                },
                "transport_contract": {
                    "interface": "wwan0",
                    "mode": "mbim",
                    "mbim_session": 0,
                }
                if shared
                else {"interface": "oaitun_ue1"},
            },
        },
    ]
    result = {
        "schema_version": 1,
        "deployment_hash": "sha256:deployment-a",
        "composition_hash": "sha256:composition-a",
        "allow_shared_ue": shared,
        "readers": readers,
    }

    result["composition_hash"] = content_hash(
        {k: v for k, v in result.items() if k != "composition_hash"}
    )
    return result


def live_evidence():
    return {
        "schema_version": 2,
        "deployment_hash": "sha256:deployment-a",
        "configuration_hash": "sha256:configuration-a",
        "cluster_identity_verified": True,
        "observed_at": "2026-09-28T23:30:00Z",
        "bindings": [
            {
                "device": "qhat01",
                "index": 1,
                "imsi": "001010000000001",
                "slice": "slice1",
                "sst": "1",
                "sd": "EMPTY",
                "dnn": "internet",
                "host": "qhat01",
                "interface": "wwan0",
                "address": "12.1.1.11",
                "mode": "mbim",
                "mbim_session": 0,
                "modem_verified": True,
                "user_plane": {
                    "verified": True,
                    "method": "icmp_echo",
                    "source_interface": "wwan0",
                    "source_address": "12.1.1.11",
                    "target_address": "12.1.1.1",
                    "target_kind": "session-network-gateway",
                    "target_interface": None,
                    "observed_at": "2026-09-28T23:30:00Z",
                },
            },
            {
                "device": "uesim02",
                "index": 2,
                "imsi": "001010000000002",
                "slice": "slice2",
                "sst": "1",
                "sd": "100000",
                "dnn": "streaming",
                "namespace": "oai",
                "pod": "oai-nr-ue2-abc",
                "container": "nr-ue",
                "pod_uid": "fixture-pod-uid",
                "interface": "oaitun_ue1",
                "address": "14.1.1.11",
                "pod_labels": {"app": "oai-nr-ue2", "extra": "ignored"},
                "software_verified": True,
                "user_plane": {
                    "verified": True,
                    "method": "icmp_echo",
                    "source_interface": "oaitun_ue1",
                    "source_address": "14.1.1.11",
                    "target_address": "12.1.1.1",
                    "target_kind": "oai-upf-tun0",
                    "target_interface": "tun0",
                    "observed_at": "2026-09-28T23:30:00Z",
                },
            },
            {
                "device": "uesim99",
                "index": 99,
                "imsi": "001010000000099",
                "slice": "slice1",
                "sst": "1",
                "sd": "EMPTY",
                "dnn": "internet",
                "namespace": "oai",
                "pod": "oai-nr-ue99-abc",
                "container": "nr-ue",
                "pod_uid": "fixture-pod-uid",
                "interface": "oaitun_ue1",
                "address": "12.1.1.99",
                "software_verified": True,
                "user_plane": {
                    "verified": True,
                    "source_interface": "oaitun_ue1",
                    "source_address": "12.1.1.99",
                    "target_address": "12.1.1.1",
                    "observed_at": "2026-09-28T23:30:00Z",
                },
            },
        ],
    }


def main():
    resolved = resolved_readers()
    fresh = live_evidence()
    authority = resolve_live_reader_executions(resolved, fresh)
    assert authority["schema_version"] == 1
    assert authority["deployment_hash"] == "sha256:deployment-a"
    assert authority["composition_hash"] == resolved_readers()["composition_hash"]
    assert authority["execution_hash"].startswith("sha256:")
    assert len(authority["readers"]) == 2

    by_reader = {row["reader_id"]: row for row in authority["readers"]}
    physical = by_reader["reader-0"]
    software = by_reader["reader-1"]
    assert physical["live"]["execution_kind"] == "physical"
    assert physical["live"]["execution"] == {"kind": "physical_host", "host": "qhat01"}
    assert physical["live"]["address"] == "12.1.1.11"
    assert physical["live"]["interface"] == "wwan0"
    assert software["live"]["execution_kind"] == "software"
    assert software["live"]["execution"] == {
        "kind": "software_namespace",
        "namespace": "oai",
        "pod": "oai-nr-ue2-abc",
        "container": "nr-ue",
        "pod_uid": "fixture-pod-uid",
    }
    assert software["live"]["address"] == "14.1.1.11"
    assert software["live"]["interface"] == "oaitun_ue1"
    assert (
        software["live"]["accepted_user_plane_probe"]["target_kind"] == "oai-upf-tun0"
    )

    path = build_path_expectation(
        software,
        destination_address="172.28.2.77",
        destination_port=1883,
    )
    assert path == {
        "schema_version": 1,
        "reader_id": "reader-1",
        "execution_ref": "reader-1/live",
        "ue_device": "uesim02",
        "session_ref": "uesim02/primary",
        "source": {
            "address": "14.1.1.11",
            "interface": "oaitun_ue1",
            "execution": {
                "kind": "software_namespace",
                "namespace": "oai",
                "pod": "oai-nr-ue2-abc",
                "container": "nr-ue",
                "pod_uid": "fixture-pod-uid",
            },
        },
        "destination": {"address": "172.28.2.77", "port": 1883, "protocol": "tcp"},
        "verified": False,
    }

    same = resolve_live_reader_executions(resolved_readers(), live_evidence())
    assert same == authority

    changed_address = live_evidence()
    changed_address["bindings"][1]["address"] = "14.1.1.12"
    changed_address["bindings"][1]["user_plane"]["source_address"] = "14.1.1.12"
    changed = resolve_live_reader_executions(resolved_readers(), changed_address)
    assert changed["execution_hash"] != authority["execution_hash"]

    shared = resolve_live_reader_executions(
        resolved_readers(shared=True), live_evidence()
    )
    assert [row["ue"]["device"] for row in shared["readers"]] == ["qhat01", "qhat01"]
    assert [row["execution_ref"] for row in shared["readers"]] == [
        "reader-0/live",
        "reader-1/live",
    ]

    wrong_hash = live_evidence()
    wrong_hash["deployment_hash"] = "sha256:other"
    expect_failure(
        lambda: resolve_live_reader_executions(resolved_readers(), wrong_hash),
        "another deployment",
    )

    missing = live_evidence()
    missing["bindings"] = [
        row for row in missing["bindings"] if row["device"] != "uesim02"
    ]
    expect_failure(
        lambda: resolve_live_reader_executions(resolved_readers(), missing),
        "no fresh live binding",
    )

    wrong_interface = live_evidence()
    wrong_interface["bindings"][1]["interface"] = "eth0"
    wrong_interface["bindings"][1]["user_plane"]["source_interface"] = "eth0"
    expect_failure(
        lambda: resolve_live_reader_executions(resolved_readers(), wrong_interface),
        "differs from expected",
    )

    wrong_namespace = live_evidence()
    wrong_namespace["bindings"][1]["namespace"] = "default"
    expect_failure(
        lambda: resolve_live_reader_executions(resolved_readers(), wrong_namespace),
        "namespace differs",
    )

    wrong_pod = live_evidence()
    wrong_pod["bindings"][1]["pod"] = "management-sidecar"
    expect_failure(
        lambda: resolve_live_reader_executions(resolved_readers(), wrong_pod),
        "pod differs",
    )

    wrong_source = live_evidence()
    wrong_source["bindings"][1]["user_plane"]["source_address"] = "10.244.0.14"
    expect_failure(
        lambda: resolve_live_reader_executions(resolved_readers(), wrong_source),
        "source address differs",
    )

    duplicate = live_evidence()
    duplicate["bindings"].append(deepcopy(duplicate["bindings"][1]))
    expect_failure(
        lambda: resolve_live_reader_executions(resolved_readers(), duplicate),
        "duplicates UE",
    )

    expect_failure(
        lambda: build_path_expectation(
            software, destination_address="broker.local", destination_port=1883
        ),
        "must be an IP address",
    )
    expect_failure(
        lambda: build_path_expectation(
            software, destination_address="172.28.2.77", destination_port=70000
        ),
        "1 to 65535",
    )

    print("Live Cellular Ambient-IoT Reader execution contract OK")


if __name__ == "__main__":
    main()
