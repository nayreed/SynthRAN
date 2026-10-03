# Copyright 2026 Rezwan Ahmad Nayreed
# SPDX-License-Identifier: Apache-2.0

"""Resolve Ambient-IoT readers onto existing cellular UE/session contracts."""

from __future__ import annotations

import copy
import re
from typing import Any

from synthran.deployment_state import content_hash

CELLULAR_READER_SCHEMA_VERSION = 1
CELLULAR_READER_INTENT_SCHEMA_VERSION = 1
CELLULAR_READER_MODE = "cellular_reader_v1"
LEGACY_SENSOR_GATEWAY_MODE = "legacy_sensor_gateway"
_SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*\Z")

_UE_IDENTITY_FIELDS = ("device", "index", "imsi", "imsi_suffix")
_SESSION_FIELDS = (
    "slice",
    "sst",
    "sd",
    "dnn",
    "address_cidr",
    "user_plane_target",
    "user_plane_probe",
)
_PLACEMENT_FIELDS = (
    "host",
    "namespace",
    "pod_labels",
    "pod_name_prefix",
    "identity_file",
)
_TRANSPORT_FIELDS = ("interface", "mode", "mbim_session")


def _nonempty_name(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _safe_id(value: Any, label: str) -> str:
    value = _nonempty_name(value, label)
    if _SAFE_ID.fullmatch(value) is None:
        raise ValueError(f"{label} must contain only safe identity characters")
    return value


def cellular_reader_intent(scenario: dict[str, Any]) -> dict[str, Any] | None:
    """Validate and normalize the versioned reader→UE composition intent.

    This function only defines intent. It does not resolve UE contracts and does
    not activate the new workload path by itself.
    """

    if not isinstance(scenario, dict):
        raise ValueError("scenario must be a mapping")
    composition = scenario.get("composition")
    if composition is None:
        return None
    if not isinstance(composition, dict):
        raise ValueError("composition must be a mapping")
    if set(composition) != {"schema_version", "cellular_readers"}:
        raise ValueError(
            "composition must contain exactly schema_version and cellular_readers"
        )
    if composition.get("schema_version") != CELLULAR_READER_INTENT_SCHEMA_VERSION:
        raise ValueError("unsupported composition schema_version")

    cellular = composition.get("cellular_readers")
    if not isinstance(cellular, dict):
        raise ValueError("composition.cellular_readers must be a mapping")
    unknown = sorted(set(cellular) - {"allow_shared_ue", "bindings"})
    if unknown:
        raise ValueError(
            "unsupported composition.cellular_readers field(s): " + ", ".join(unknown)
        )
    allow_shared_ue = cellular.get("allow_shared_ue", False)
    if not isinstance(allow_shared_ue, bool):
        raise ValueError("composition.cellular_readers.allow_shared_ue must be boolean")

    raw_bindings = cellular.get("bindings")
    if not isinstance(raw_bindings, dict) or not raw_bindings:
        raise ValueError(
            "composition.cellular_readers.bindings must be a non-empty mapping"
        )
    bindings: dict[str, dict[str, str]] = {}
    for raw_reader, raw_binding in raw_bindings.items():
        reader = _safe_id(raw_reader, "reader binding key")
        if not isinstance(raw_binding, dict) or set(raw_binding) != {"ue"}:
            raise ValueError(
                f"reader binding {reader!r} must contain exactly one 'ue' reference"
            )
        ue = _safe_id(raw_binding.get("ue"), f"reader {reader} UE")
        bindings[reader] = {"ue": ue}

    conflicts = []
    devices = scenario.get("devices")
    if isinstance(devices, dict):
        for name, device in devices.items():
            if isinstance(device, dict) and "gateway" in device:
                conflicts.append(str(name))
    if conflicts:
        raise ValueError(
            "composition.cellular_readers and devices[*].gateway are competing "
            "authorities; remove gateway from device(s): "
            + ", ".join(sorted(conflicts))
        )

    return {
        "schema_version": CELLULAR_READER_INTENT_SCHEMA_VERSION,
        "mode": CELLULAR_READER_MODE,
        "allow_shared_ue": allow_shared_ue,
        "bindings": bindings,
    }


def composition_mode(scenario: dict[str, Any]) -> str:
    return (
        CELLULAR_READER_MODE
        if cellular_reader_intent(scenario) is not None
        else LEGACY_SENSOR_GATEWAY_MODE
    )


def _reader_map(readers: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    if not isinstance(readers, list) or not readers:
        raise ValueError("reader inventory must be a non-empty list")
    resolved: dict[str, dict[str, Any]] = {}
    for item in readers:
        if not isinstance(item, dict):
            raise ValueError("reader inventory entries must be mappings")
        identity = _nonempty_name(item.get("reader_id"), "reader_id")
        if identity in resolved:
            raise ValueError(f"duplicate reader identity: {identity}")
        resolved[identity] = copy.deepcopy(item)
    return resolved


def validate_reader_binding_coverage(
    readers: list[dict[str, Any]],
    bindings: dict[str, Any],
) -> dict[str, str]:
    """Require one explicit UE reference for every modeled reader identity."""

    readers_by_id = _reader_map(readers)
    requested = _binding_map(bindings)
    missing = sorted(set(readers_by_id) - set(requested))
    unknown = sorted(set(requested) - set(readers_by_id))
    if missing:
        raise ValueError(
            "cellular binding missing for reader(s): " + ", ".join(missing)
        )
    if unknown:
        raise ValueError(
            "cellular binding references unknown reader(s): " + ", ".join(unknown)
        )
    return requested


def _ue_map(ues: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    if not isinstance(ues, list) or not ues:
        raise ValueError("cellular UE contracts must be a non-empty list")
    resolved: dict[str, dict[str, Any]] = {}
    for item in ues:
        if not isinstance(item, dict):
            raise ValueError("cellular UE contracts must be mappings")
        device = _nonempty_name(item.get("device"), "UE device")
        if device in resolved:
            raise ValueError(f"duplicate cellular UE identity: {device}")
        resolved[device] = copy.deepcopy(item)
    return resolved


def _binding_map(bindings: dict[str, Any]) -> dict[str, str]:
    if not isinstance(bindings, dict) or not bindings:
        raise ValueError("reader bindings must be a non-empty mapping")
    result: dict[str, str] = {}
    for reader, binding in bindings.items():
        reader_id = _nonempty_name(reader, "reader binding key")
        if not isinstance(binding, dict) or set(binding) != {"ue"}:
            raise ValueError(
                f"reader binding {reader_id!r} must contain exactly one 'ue' reference"
            )
        result[reader_id] = _nonempty_name(binding.get("ue"), f"reader {reader_id} UE")
    return result


def _tunnel(contract: dict[str, Any]) -> dict[str, Any]:
    value = contract.get("tunnel", {})
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(
            f"UE {contract.get('device')!r} tunnel contract must be a mapping"
        )
    return value


def _select(source: dict[str, Any], fields: tuple[str, ...]) -> dict[str, Any]:
    return {key: copy.deepcopy(source[key]) for key in fields if key in source}


def _resolved_reader(
    reader: dict[str, Any],
    ue: dict[str, Any],
) -> dict[str, Any]:
    tunnel = _tunnel(ue)
    device = str(ue["device"])
    session = _select(ue, _SESSION_FIELDS)
    session.update(
        {
            # Logical SynthRAN session identity only. Do not fabricate a 3GPP
            # PDU Session ID when a backend has not exposed one authoritatively.
            "session_ref": f"{device}/primary",
            "pdu_session_id": ue.get("pdu_session_id"),
        }
    )
    return {
        "reader_id": reader["reader_id"],
        "ambient_iot": copy.deepcopy(reader),
        "cellular": {
            "ue": _select(ue, _UE_IDENTITY_FIELDS),
            "session": session,
            "placement": _select(tunnel, _PLACEMENT_FIELDS),
            "transport_contract": _select(tunnel, _TRANSPORT_FIELDS),
        },
    }


def resolve_cellular_readers(
    readers: list[dict[str, Any]],
    bindings: dict[str, Any],
    ue_contracts: list[dict[str, Any]],
    *,
    deployment_hash: str | None = None,
    allow_shared_ue: bool = False,
) -> dict[str, Any]:
    """Compose reader identities with existing UE/session authority.

    This resolver does not configure routes or prove N6 traversal. It records
    which cellular UE/session contract each Ambient-IoT reader is intended to
    use. Route/path proof remains a later runtime responsibility.
    """

    if not isinstance(allow_shared_ue, bool):
        raise ValueError("allow_shared_ue must be boolean")
    if deployment_hash is not None:
        _nonempty_name(deployment_hash, "deployment_hash")

    readers_by_id = _reader_map(readers)
    ues_by_device = _ue_map(ue_contracts)
    requested = validate_reader_binding_coverage(readers, bindings)

    referenced: list[str] = []
    resolved: list[dict[str, Any]] = []
    for reader_id, reader in readers_by_id.items():
        device = requested[reader_id]
        ue = ues_by_device.get(device)
        if ue is None:
            raise ValueError(
                f"reader {reader_id!r} references unknown cellular UE {device!r}"
            )
        referenced.append(device)
        resolved.append(_resolved_reader(reader, ue))

    if not allow_shared_ue:
        duplicates = sorted(
            {device for device in referenced if referenced.count(device) > 1}
        )
        if duplicates:
            raise ValueError(
                "multiple readers reference the same cellular UE without explicit sharing: "
                + ", ".join(duplicates)
            )

    authority = {
        "schema_version": CELLULAR_READER_SCHEMA_VERSION,
        "deployment_hash": deployment_hash,
        "allow_shared_ue": allow_shared_ue,
        "readers": resolved,
    }
    authority["composition_hash"] = content_hash(authority)
    return authority


def resolve_cellular_readers_for_deployment(
    readers: list[dict[str, Any]],
    scenario: dict[str, Any],
    deployment: dict[str, Any],
    *,
    deployment_hash: str,
) -> dict[str, Any] | None:
    """Bind reader composition intent to one resolved deployment authority."""

    intent = cellular_reader_intent(scenario)
    if intent is None:
        return None
    if not isinstance(deployment, dict):
        raise ValueError("resolved deployment must be a mapping")
    ue_contracts = deployment.get("ues")
    if not isinstance(ue_contracts, list) or not ue_contracts:
        raise ValueError("resolved deployment has no cellular UE contracts")
    return resolve_cellular_readers(
        readers,
        intent["bindings"],
        ue_contracts,
        deployment_hash=deployment_hash,
        allow_shared_ue=intent["allow_shared_ue"],
    )
