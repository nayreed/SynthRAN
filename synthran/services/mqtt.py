# Copyright 2026 Rezwan Ahmad Nayreed
# SPDX-License-Identifier: Apache-2.0

"""Reusable MQTT service endpoint authority and evidence contracts."""

from __future__ import annotations

import ipaddress
import re
from typing import Any

from synthran.deployment_state import content_hash

MQTT_SERVICE_SCHEMA_VERSION = 1
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")
_SAFE_TOPIC = re.compile(r"[A-Za-z0-9][A-Za-z0-9_./-]*\Z")
_SAFE_HOST = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*\Z")


def _mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a mapping")
    return value


def _safe(value: Any, pattern: re.Pattern[str], label: str) -> str:
    if not isinstance(value, str) or not value or pattern.fullmatch(value) is None:
        raise ValueError(f"{label} is invalid")
    return value


def build_mqtt_service_intent(
    mqtt: dict[str, Any],
    deployment: dict[str, Any],
    *,
    service_id: str,
    deployment_hash: str,
    workload_schema_version: int,
    composition_hash: str | None = None,
) -> dict[str, Any]:
    """Build immutable MQTT service intent before host-side resolution.

    Composed/schema-v2 workloads require an explicit endpoint because automatic
    data-network service resolution is not yet implemented. Legacy schema-v1
    workloads keep the historical default-interface fallback, but that fallback
    is labeled explicitly and cannot be mistaken for authoritative N6 selection.
    """

    mqtt = _mapping(mqtt, "mqtt service configuration")
    deployment = _mapping(deployment, "deployment")
    service_id = _safe(service_id, _SAFE_ID, "service_id")
    deployment_hash = _safe(deployment_hash, _SAFE_HOST, "deployment_hash")
    if workload_schema_version not in {1, 2}:
        raise ValueError("unsupported workload schema for MQTT service")

    nodes = _mapping(deployment.get("nodes"), "deployment.nodes")
    broker_host = nodes.get("broker", nodes.get("core"))
    broker_host = _safe(broker_host, _SAFE_HOST, "MQTT service placement host")

    port = mqtt.get("port", 1883)
    if not isinstance(port, int) or isinstance(port, bool) or not 1 <= port <= 65535:
        raise ValueError("MQTT service port must be an integer from 1 to 65535")
    topic_prefix = _safe(
        mqtt.get("topic_prefix", "synthran"), _SAFE_TOPIC, "MQTT topic prefix"
    )

    requested = mqtt.get("broker_address")
    if requested is not None:
        requested = _safe(str(requested), _SAFE_HOST, "MQTT requested endpoint")
        endpoint_authority = "explicit_configuration"
    elif workload_schema_version == 2:
        raise ValueError(
            "composed workload requires an explicit mqtt.broker_address; "
            "automatic data-network endpoint selection is not supported"
        )
    else:
        endpoint_authority = "legacy_runtime_default_ipv4"

    if workload_schema_version == 2:
        if not isinstance(composition_hash, str) or not composition_hash:
            raise ValueError("composed MQTT service intent requires composition_hash")
    elif composition_hash is not None:
        raise ValueError("legacy MQTT service intent cannot claim a composition_hash")

    intent = {
        "schema_version": MQTT_SERVICE_SCHEMA_VERSION,
        "service_id": service_id,
        "kind": "mqtt",
        "deployment_hash": deployment_hash,
        "composition_hash": composition_hash,
        "workload_schema_version": workload_schema_version,
        "placement": {"host": broker_host},
        "requested_endpoint": requested,
        "endpoint_authority": endpoint_authority,
        "port": port,
        "protocol": "tcp",
        "topic_prefix": topic_prefix,
    }
    intent["intent_hash"] = content_hash(intent)
    return intent


def seal_mqtt_service_endpoint(
    intent: dict[str, Any],
    *,
    resolved_address: str,
    local_addresses: list[str],
) -> dict[str, Any]:
    """Seal one resolved local IPv4 listener as the service endpoint."""

    intent = _mapping(intent, "MQTT service intent")
    if intent.get("schema_version") != MQTT_SERVICE_SCHEMA_VERSION:
        raise ValueError("unsupported MQTT service intent schema")
    expected_hash = intent.get("intent_hash")
    unsigned = {key: value for key, value in intent.items() if key != "intent_hash"}
    if expected_hash != content_hash(unsigned):
        raise ValueError("MQTT service intent failed its integrity check")
    try:
        address = str(ipaddress.ip_address(resolved_address))
    except ValueError as exc:
        raise ValueError(
            "resolved MQTT service endpoint must be an IP address"
        ) from exc
    if ipaddress.ip_address(address).version != 4:
        raise ValueError("MQTT service adapter currently requires IPv4")
    try:
        requested_ip = ipaddress.ip_address(intent.get("requested_endpoint"))
    except ValueError:
        requested_ip = None  # A hostname is resolved and checked on the service host.
    if requested_ip is not None and str(requested_ip) != address:
        raise ValueError("resolved MQTT address differs from the requested endpoint")
    normalized_local: set[str] = set()
    for candidate in local_addresses:
        try:
            normalized_local.add(str(ipaddress.ip_address(candidate)))
        except ValueError as exc:
            raise ValueError(
                "MQTT service local address inventory contains invalid IP"
            ) from exc
    if address not in normalized_local:
        raise ValueError(
            "resolved MQTT service endpoint is not local to its placement host"
        )

    result = {
        **intent,
        "endpoint": {
            "address": address,
            "port": intent["port"],
            "protocol": intent["protocol"],
        },
        "local_binding_verified": True,
    }
    result["service_hash"] = content_hash(result)
    return result
