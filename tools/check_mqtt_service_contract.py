#!/usr/bin/env python3
"""Contract checks for permanent MQTT service ownership."""

from __future__ import annotations

from pathlib import Path

from synthran.services.mqtt import build_mqtt_service_intent, seal_mqtt_service_endpoint

ROOT = Path(__file__).resolve().parents[1]


def expect_failure(action, fragment):
    try:
        action()
    except ValueError as exc:
        assert fragment in str(exc), exc
    else:
        raise AssertionError(f"expected failure containing {fragment!r}")


def deployment():
    return {
        "nodes": {"core": "sopnode-f2", "ran": "sopnode-f3", "broker": "sopnode-f2"}
    }


def main():
    composed = build_mqtt_service_intent(
        {"broker_address": "172.28.2.77", "port": 1883, "topic_prefix": "synthran"},
        deployment(),
        service_id="mqtt-abcd1234",
        deployment_hash="sha256:deployment",
        workload_schema_version=2,
        composition_hash="sha256:composition",
    )
    assert composed["endpoint_authority"] == "explicit_configuration"
    assert composed["requested_endpoint"] == "172.28.2.77"
    assert composed["placement"] == {"host": "sopnode-f2"}
    assert composed["intent_hash"].startswith("sha256:")

    sealed = seal_mqtt_service_endpoint(
        composed,
        resolved_address="172.28.2.77",
        local_addresses=["10.0.0.2", "172.28.2.77"],
    )
    assert sealed["endpoint"] == {
        "address": "172.28.2.77",
        "port": 1883,
        "protocol": "tcp",
    }
    assert sealed["local_binding_verified"] is True
    assert sealed["service_hash"].startswith("sha256:")

    legacy = build_mqtt_service_intent(
        {"port": 1883, "topic_prefix": "synthran"},
        deployment(),
        service_id="mqtt-legacy",
        deployment_hash="sha256:deployment",
        workload_schema_version=1,
    )
    assert legacy["requested_endpoint"] is None
    assert legacy["endpoint_authority"] == "legacy_runtime_default_ipv4"
    assert legacy["composition_hash"] is None

    expect_failure(
        lambda: build_mqtt_service_intent(
            {"port": 1883},
            deployment(),
            service_id="mqtt-composed",
            deployment_hash="sha256:deployment",
            workload_schema_version=2,
            composition_hash="sha256:composition",
        ),
        "requires an explicit mqtt.broker_address",
    )
    expect_failure(
        lambda: seal_mqtt_service_endpoint(
            composed,
            resolved_address="192.0.2.55",
            local_addresses=["172.28.2.77"],
        ),
        "not local",
    )

    role = (ROOT / "synthran/services/ansible/roles/mqtt_service/tasks/main.yml").read_text()
    cleanup = (ROOT / "synthran/services/ansible/roles/mqtt_service/tasks/cleanup.yml").read_text()
    collect = (ROOT / "synthran/services/ansible/roles/mqtt_service/tasks/collect.yml").read_text()
    mqtt_playbook = (ROOT / "synthran/experiment_runtime/ansible/playbooks/mqtt.yml").read_text()
    legacy_role = (ROOT / "synthran/experiment_runtime/ansible/roles/broker/tasks/main.yml").read_text()
    physical = (ROOT / "synthran/experiment_runtime/ansible/roles/publisher/tasks/prepare.yml").read_text()
    software = (ROOT / "synthran/experiment_runtime/ansible/roles/software_ue_publish/tasks/main.yml").read_text()

    for marker in (
        "Require explicit endpoint authority for composed workloads",
        "synthran_mqtt_local_candidates | length == 1",
        "map('regex_search', '^[0-9.]+')",
        "synthran-mqtt-collector-{{ synthran_mqtt_service_id }}",
        "mqtt-service-observation.json",
    ):
        assert marker in role, marker
    assert "legacy_runtime_default_ipv4" in role
    assert "/opt/synthran/services/{{ synthran_mqtt_service_id }}/source" in role
    assert "/opt/synthran-source" not in role
    assert "tasks_from: cleanup.yml" in (ROOT / "synthran/experiment_runtime/ansible/playbooks/cleanup.yml").read_text()
    assert "synthran_mqtt_service_id" in cleanup
    assert "roles: [mqtt_service]" in mqtt_playbook
    assert "tasks_from: collect.yml" in mqtt_playbook
    assert "synthran-collector" not in mqtt_playbook
    assert "/var/log/synthran/receipts-" not in mqtt_playbook
    assert "synthran-mqtt-collector-{{ synthran_mqtt_service_id }}" in collect
    assert "/var/log/synthran/{{ synthran_mqtt_service_id }}/receipts.jsonl" in collect
    assert "name: mqtt_service" in legacy_role
    assert "listener {{ mqtt_port }}" not in legacy_role
    assert "hostvars[groups['broker_node'][0]].synthran_mqtt_listener_address" in physical
    assert "hostvars[groups['broker_node'][0]].synthran_mqtt_listener_address" in software
    assert "ansible_default_ipv4.address" not in physical
    assert "ansible_default_ipv4.address" not in software

    print("Permanent MQTT service contract OK")


if __name__ == "__main__":
    main()
