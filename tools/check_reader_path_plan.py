#!/usr/bin/env python3
"""Contract checks for immutable reader-to-service path planning."""

from __future__ import annotations

import json
import tempfile
from copy import deepcopy
from pathlib import Path

from synthran.deployment_state import content_hash
from synthran.execution.path import (
    build_reader_path_plan,
    prepare_path_plan_files,
)
from synthran.services.mqtt import build_mqtt_service_intent, seal_mqtt_service_endpoint

ROOT = Path(__file__).resolve().parents[1]


def expect_failure(action, fragment):
    try:
        action()
    except ValueError as exc:
        assert fragment in str(exc), exc
    else:
        raise AssertionError(f"expected failure containing {fragment!r}")


def execution(reader, ue, address, *, interface, execution):
    return {
        "reader_id": reader,
        "execution_ref": f"{reader}/live",
        "ue": {"device": ue, "index": 1, "imsi": "001010000000001"},
        "session": {
            "session_ref": f"{ue}/primary",
            "slice": "slice1",
            "sst": "1",
            "sd": "EMPTY",
            "dnn": "internet",
        },
        "live": {
            "address": address,
            "interface": interface,
            "execution_kind": "physical" if execution["kind"] == "physical_host" else "software",
            "execution": execution,
            "accepted_user_plane_probe": {
                "verified": True,
                "source_address": address,
                "source_interface": interface,
            },
        },
    }


def executions(shared=False):
    first = execution(
        "reader-0",
        "qhat01" if shared else "uesim01",
        "12.1.1.11",
        interface="wwan0" if shared else "oaitun_ue1",
        execution={"kind": "physical_host", "host": "qhat01"}
        if shared
        else {
            "kind": "software_namespace",
            "namespace": "oai",
            "pod": "oai-nr-ue-abc",
            "container": "nr-ue",
        },
    )
    if shared:
        second = deepcopy(first)
        second["reader_id"] = "reader-1"
        second["execution_ref"] = "reader-1/live"
    else:
        second = execution(
            "reader-1",
            "uesim02",
            "14.1.1.11",
            interface="oaitun_ue1",
            execution={
                "kind": "software_namespace",
                "namespace": "oai",
                "pod": "oai-nr-ue2-abc",
                "container": "nr-ue",
            },
        )
        second["ue"].update({"index": 2, "imsi": "001010000000002"})
        second["session"].update({
            "session_ref": "uesim02/primary",
            "slice": "slice2",
            "sd": "100000",
            "dnn": "streaming",
        })
    document = {
        "schema_version": 1,
        "deployment_hash": "sha256:deployment",
        "composition_hash": "sha256:composition",
        "live_evidence_observed_at": "2026-09-28T23:50:00Z",
        "readers": [first, second],
    }
    document["execution_hash"] = content_hash(document)
    return document


def service():
    intent = build_mqtt_service_intent(
        {"broker_address": "172.28.2.77", "port": 1883, "topic_prefix": "synthran"},
        {"nodes": {"core": "sopnode-f2", "ran": "sopnode-f3", "broker": "sopnode-f2"}},
        service_id="mqtt-path-test",
        deployment_hash="sha256:deployment",
        workload_schema_version=2,
        composition_hash="sha256:composition",
    )
    sealed = seal_mqtt_service_endpoint(
        intent,
        resolved_address="172.28.2.77",
        local_addresses=["172.28.2.77", "10.10.0.2"],
    )
    sealed["observed_at"] = "2026-09-28T23:51:00Z"
    return intent, sealed


def main():
    intent, sealed = service()
    plan = build_reader_path_plan(executions(), sealed)
    assert plan["schema_version"] == 1
    assert plan["deployment_hash"] == "sha256:deployment"
    assert plan["composition_hash"] == "sha256:composition"
    assert plan["execution_hash"] == executions()["execution_hash"]
    assert plan["service_hash"] == sealed["service_hash"]
    assert plan["path_plan_hash"].startswith("sha256:")
    assert len(plan["paths"]) == 2
    by_ue = {row["ue_device"]: row for row in plan["paths"]}
    assert by_ue["uesim01"]["reader_ids"] == ["reader-0"]
    assert by_ue["uesim02"]["reader_ids"] == ["reader-1"]
    for row in plan["paths"]:
        assert row["destination"] == {
            "address": "172.28.2.77",
            "port": 1883,
            "protocol": "tcp",
        }
        assert row["activation"] == {
            "required": True,
            "verified": False,
            "mutation": None,
        }

    shared_plan = build_reader_path_plan(executions(shared=True), sealed)
    assert len(shared_plan["paths"]) == 1
    assert shared_plan["paths"][0]["reader_ids"] == ["reader-0", "reader-1"]
    assert shared_plan["paths"][0]["ue_device"] == "qhat01"

    other_deployment = deepcopy(sealed)
    other_deployment["deployment_hash"] = "sha256:other"
    expect_failure(
        lambda: build_reader_path_plan(executions(), other_deployment),
        "another deployment",
    )
    other_composition = deepcopy(sealed)
    other_composition["composition_hash"] = "sha256:other"
    expect_failure(
        lambda: build_reader_path_plan(executions(), other_composition),
        "another reader composition",
    )
    unverified = deepcopy(sealed)
    unverified["local_binding_verified"] = False
    expect_failure(
        lambda: build_reader_path_plan(executions(), unverified),
        "not locally bound",
    )

    tampered_execution = executions()
    tampered_execution["readers"][0]["live"]["address"] = "10.244.0.14"
    expect_failure(
        lambda: build_reader_path_plan(tampered_execution, sealed),
        "execution graph failed its integrity check",
    )
    tampered_service = deepcopy(sealed)
    tampered_service["endpoint"]["address"] = "192.0.2.55"
    expect_failure(
        lambda: build_reader_path_plan(executions(), tampered_service),
        "service endpoint failed its integrity check",
    )

    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        executions_path = root / "executions.json"
        intent_path = root / "intent.json"
        observation_path = root / "observation.json"
        service_path = root / "service.json"
        plan_path = root / "plan.json"
        executions_path.write_text(json.dumps(executions()), encoding="utf-8")
        intent_path.write_text(json.dumps(intent), encoding="utf-8")
        observation_path.write_text(
            json.dumps({
                "schema_version": 1,
                "service_id": "mqtt-path-test",
                "placement_host": "sopnode-f2",
                "requested_endpoint": "172.28.2.77",
                "endpoint_authority": "explicit_configuration",
                "resolved_address": "172.28.2.77",
                "local_addresses": ["172.28.2.77", "10.10.0.2"],
                "port": 1883,
                "protocol": "tcp",
                "topic_prefix": "synthran",
                "observed_at": "2026-09-28T23:51:00Z",
            }),
            encoding="utf-8",
        )
        prepared = prepare_path_plan_files(
            executions_path=executions_path,
            service_intent_path=intent_path,
            service_observation_path=observation_path,
            service_output_path=service_path,
            plan_output_path=plan_path,
        )
        assert json.loads(plan_path.read_text()) == prepared
        persisted_service = json.loads(service_path.read_text())
        assert persisted_service["service_hash"] == sealed["service_hash"]
        assert persisted_service["observed_at"] == "2026-09-28T23:51:00Z"

    source = (ROOT / "synthran/execution/path.py").read_text(encoding="utf-8")
    for forbidden in ("ip route", "ip rule", "subprocess.run", "os.system", "kubectl exec"):
        assert forbidden not in source, forbidden

    playbook = (ROOT / "synthran/experiment_runtime/ansible/playbooks/mqtt.yml").read_text(encoding="utf-8")
    service_pos = playbook.index("roles: [mqtt_service]")
    plan_pos = playbook.index("Prepare immutable reader service path plan")
    software_pos = playbook.index("Replay telemetry through software UE tunnels")
    physical_pos = playbook.index("Prepare R2Lab UE publisher runtimes")
    assert service_pos < plan_pos < software_pos
    assert service_pos < plan_pos < physical_pos
    assert "synthran.execution.path" in playbook
    assert "--plan-output" in playbook

    runner = (ROOT / "synthran/experiment_runtime/runner.py").read_text(encoding="utf-8")
    assert "resolve_live_reader_executions" in runner
    assert 'resolved-reader-executions.json' in runner
    assert '"synthran_reader_executions_file"' in runner
    assert "_write_live_reader_executions(run, eligible)" in runner

    print("Immutable reader service path planning contract OK")


if __name__ == "__main__":
    main()
