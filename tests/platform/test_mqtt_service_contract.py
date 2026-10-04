"""Permanent MQTT service ownership contracts."""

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

    schema_v1 = build_mqtt_service_intent(
        {"port": 1883, "topic_prefix": "synthran"},
        deployment(),
        service_id="mqtt-schema-v1",
        deployment_hash="sha256:deployment",
        workload_schema_version=1,
    )
    assert schema_v1["requested_endpoint"] is None
    assert schema_v1["endpoint_authority"] == "legacy_runtime_default_ipv4"
    assert schema_v1["composition_hash"] is None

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
        "differs from the requested",
    )

    print("Permanent MQTT service contract OK")


def test_mqtt_service_authority_contract():
    main()


if __name__ == "__main__":
    main()
