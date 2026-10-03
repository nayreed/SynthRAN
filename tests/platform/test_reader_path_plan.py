"""Immutable reader-to-service path planning contracts."""

from __future__ import annotations

import json
import tempfile
from copy import deepcopy
from pathlib import Path

from synthran.execution.path import (
    build_reader_path_plan,
    prepare_path_plan_files,
)
from tests.fixtures.reader_path import executions, service


def expect_failure(action, fragment):
    try:
        action()
    except ValueError as exc:
        assert fragment in str(exc), exc
    else:
        raise AssertionError(f"expected failure containing {fragment!r}")


def test_reader_path_plan_contract():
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
            json.dumps(
                {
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
                }
            ),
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

    print("Immutable reader service path planning contract OK")
