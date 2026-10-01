# Copyright 2026 Rezwan Ahmad Nayreed
# SPDX-License-Identifier: Apache-2.0

"""Join Cellular Ambient-IoT Readers to fresh live UE execution bindings."""

from __future__ import annotations

import copy
import ipaddress
from typing import Any

from synthran.deployment_state import content_hash
from synthran.execution.authority import check_hash

LIVE_READER_EXECUTION_SCHEMA_VERSION = 1


def _mapping(value: Any, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a mapping")
    return value


def _nonempty(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _reader_rows(resolved: dict[str, Any]) -> list[dict[str, Any]]:
    if resolved.get("schema_version") != 1:
        raise ValueError("unsupported resolved cellular reader schema")
    readers = resolved.get("readers")
    if not isinstance(readers, list) or not readers:
        raise ValueError("resolved cellular reader graph has no readers")
    return readers


def _live_by_device(live_evidence: dict[str, Any]) -> dict[str, dict[str, Any]]:
    if live_evidence.get("schema_version") != 2:
        raise ValueError("unsupported fresh live-testbed evidence schema")
    if live_evidence.get("cluster_identity_verified") is not True:
        raise ValueError("fresh live-testbed evidence lacks verified cluster identity")
    bindings = live_evidence.get("bindings")
    if not isinstance(bindings, list) or not bindings:
        raise ValueError("fresh live-testbed evidence has no UE bindings")
    result: dict[str, dict[str, Any]] = {}
    for binding in bindings:
        binding = _mapping(binding, "live UE binding")
        device = _nonempty(binding.get("device"), "live UE device")
        if device in result:
            raise ValueError(f"fresh live-testbed evidence duplicates UE {device!r}")
        result[device] = binding
    return result


def _expected_placement(cellular: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    placement = _mapping(cellular.get("placement", {}), "reader placement")
    if placement.get("host"):
        return "physical", placement
    if placement.get("namespace"):
        return "software", placement
    raise ValueError(
        "resolved reader placement identifies neither a physical host nor software namespace"
    )


def _match_identity(
    reader_id: str,
    cellular: dict[str, Any],
    live: dict[str, Any],
) -> None:
    expected_ue = _mapping(cellular.get("ue"), f"reader {reader_id} cellular UE")
    expected_session = _mapping(
        cellular.get("session"), f"reader {reader_id} cellular session"
    )
    for field in ("device", "index", "imsi"):
        expected = expected_ue.get(field)
        if expected is not None and live.get(field) != expected:
            raise ValueError(
                f"reader {reader_id} live UE {field} differs from the resolved composition"
            )
    for field in ("slice", "sst", "sd", "dnn"):
        expected = expected_session.get(field)
        if expected is not None and str(live.get(field)) != str(expected):
            raise ValueError(
                f"reader {reader_id} live session {field} differs from the resolved composition"
            )


def _match_transport(
    reader_id: str,
    cellular: dict[str, Any],
    live: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    mode, placement = _expected_placement(cellular)
    expected_transport = _mapping(
        cellular.get("transport_contract", {}),
        f"reader {reader_id} transport contract",
    )
    interface = _nonempty(live.get("interface"), f"reader {reader_id} live interface")
    expected_interface = expected_transport.get("interface")
    if expected_interface and interface != expected_interface:
        raise ValueError(
            f"reader {reader_id} live interface {interface!r} differs from expected {expected_interface!r}"
        )

    if mode == "physical":
        if live.get("modem_verified") is not True:
            raise ValueError(
                f"reader {reader_id} physical UE has no verified modem binding"
            )
        if live.get("host") != placement.get("host"):
            raise ValueError(
                f"reader {reader_id} live physical host differs from expected placement"
            )
        for field in ("mode", "mbim_session"):
            expected = expected_transport.get(field)
            if expected is not None and live.get(field) != expected:
                raise ValueError(
                    f"reader {reader_id} live physical {field} differs from expected transport"
                )
        execution = {"kind": "physical_host", "host": live["host"]}
    else:
        if live.get("software_verified") is not True:
            raise ValueError(
                f"reader {reader_id} software UE has no verified runtime binding"
            )
        namespace = placement.get("namespace")
        if live.get("namespace") != namespace:
            raise ValueError(
                f"reader {reader_id} live namespace differs from expected placement"
            )
        prefix = placement.get("pod_name_prefix")
        if prefix and not str(live.get("pod", "")).startswith(str(prefix)):
            raise ValueError(
                f"reader {reader_id} live pod differs from expected placement"
            )
        labels = placement.get("pod_labels", {})
        live_labels = live.get("pod_labels", {})
        if labels and not all(
            live_labels.get(key) == value for key, value in labels.items()
        ):
            raise ValueError(
                f"reader {reader_id} live pod labels differ from expected placement"
            )
        execution = {
            "kind": "software_namespace",
            "namespace": namespace,
            "pod": _nonempty(live.get("pod"), f"reader {reader_id} live pod"),
            "pod_uid": _nonempty(
                live.get("pod_uid"), f"reader {reader_id} live pod UID"
            ),
            "container": _nonempty(
                live.get("container"), f"reader {reader_id} live UE container"
            ),
        }
    return mode, execution


def _live_user_plane(reader_id: str, live: dict[str, Any]) -> dict[str, Any]:
    address = _nonempty(live.get("address"), f"reader {reader_id} live PDU address")
    try:
        ipaddress.ip_address(address)
    except ValueError as exc:
        raise ValueError(f"reader {reader_id} live PDU address is invalid") from exc
    user_plane = _mapping(
        live.get("user_plane"), f"reader {reader_id} accepted user-plane probe"
    )
    if user_plane.get("verified") is not True:
        raise ValueError(
            f"reader {reader_id} accepted user-plane probe is not verified"
        )
    if user_plane.get("source_address") != address:
        raise ValueError(
            f"reader {reader_id} accepted user-plane source address differs from live PDU address"
        )
    if user_plane.get("source_interface") != live.get("interface"):
        raise ValueError(
            f"reader {reader_id} accepted user-plane interface differs from live UE interface"
        )
    return copy.deepcopy(user_plane)


def resolve_live_reader_executions(
    resolved_readers: dict[str, Any],
    live_evidence: dict[str, Any],
) -> dict[str, Any]:
    """Resolve every Gate-3 reader onto a fresh live UE execution context.

    This function is read-only. It proves identity and execution placement only;
    it does not create routes and does not claim the application path to N6.
    """

    deployment_hash = _nonempty(
        resolved_readers.get("deployment_hash"), "resolved reader deployment_hash"
    )
    if live_evidence.get("deployment_hash") != deployment_hash:
        raise ValueError("fresh live-testbed evidence belongs to another deployment")
    composition_hash = _nonempty(
        resolved_readers.get("composition_hash"), "resolved reader composition_hash"
    )
    check_hash(resolved_readers, "composition_hash")
    live_by_device = _live_by_device(live_evidence)

    rows: list[dict[str, Any]] = []
    seen_readers: set[str] = set()
    for reader in _reader_rows(resolved_readers):
        reader = _mapping(reader, "resolved reader")
        reader_id = _nonempty(reader.get("reader_id"), "reader_id")
        if reader_id in seen_readers:
            raise ValueError(f"resolved reader graph duplicates reader {reader_id!r}")
        seen_readers.add(reader_id)
        cellular = _mapping(
            reader.get("cellular"), f"reader {reader_id} cellular binding"
        )
        ue = _mapping(cellular.get("ue"), f"reader {reader_id} UE")
        device = _nonempty(ue.get("device"), f"reader {reader_id} UE device")
        live = live_by_device.get(device)
        if live is None:
            raise ValueError(
                f"reader {reader_id} has no fresh live binding for UE {device!r}"
            )
        _match_identity(reader_id, cellular, live)
        execution_kind, execution = _match_transport(reader_id, cellular, live)
        user_plane = _live_user_plane(reader_id, live)
        rows.append(
            {
                "reader_id": reader_id,
                "execution_ref": f"{reader_id}/live",
                "ue": copy.deepcopy(ue),
                "session": copy.deepcopy(cellular["session"]),
                "live": {
                    "address": live["address"],
                    "interface": live["interface"],
                    "execution_kind": execution_kind,
                    "execution": execution,
                    "accepted_user_plane_probe": user_plane,
                },
            }
        )

    authority = {
        "schema_version": LIVE_READER_EXECUTION_SCHEMA_VERSION,
        "deployment_hash": deployment_hash,
        "composition_hash": composition_hash,
        "live_evidence_observed_at": live_evidence.get("observed_at"),
        "readers": rows,
    }
    authority["execution_hash"] = content_hash(authority)
    return authority


def build_path_expectation(
    execution: dict[str, Any],
    *,
    destination_address: str,
    destination_port: int,
    protocol: str = "tcp",
) -> dict[str, Any]:
    """Create the path contract later activation/attestation must satisfy."""

    execution = _mapping(execution, "live reader execution")
    reader_id = _nonempty(execution.get("reader_id"), "path reader_id")
    live = _mapping(execution.get("live"), f"reader {reader_id} live execution")
    try:
        ipaddress.ip_address(destination_address)
    except ValueError as exc:
        raise ValueError("path destination_address must be an IP address") from exc
    if not isinstance(destination_port, int) or not 1 <= destination_port <= 65535:
        raise ValueError("path destination_port must be an integer from 1 to 65535")
    protocol = str(protocol).lower()
    if protocol not in {"tcp", "udp"}:
        raise ValueError("path protocol must be tcp or udp")
    return {
        "schema_version": 1,
        "reader_id": reader_id,
        "execution_ref": execution["execution_ref"],
        "ue_device": execution["ue"]["device"],
        "session_ref": execution["session"]["session_ref"],
        "source": {
            "address": live["address"],
            "interface": live["interface"],
            "execution": copy.deepcopy(live["execution"]),
        },
        "destination": {
            "address": destination_address,
            "port": destination_port,
            "protocol": protocol,
        },
        "verified": False,
    }
