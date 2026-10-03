# Copyright 2026 Rezwan Ahmad Nayreed
# SPDX-License-Identifier: Apache-2.0

"""Transport-neutral decoded observations from Ambient-IoT readers."""

from __future__ import annotations

from typing import Any

DECODED_OBSERVATION_SCHEMA_VERSION = 1


def reader_id(model_reader_id: int) -> str:
    """Return the canonical transitional identity for a modeled reader."""

    return f"reader-{int(model_reader_id)}"


def _behaviors(result: dict[str, Any]):
    if "bs_behaviors" in result:
        return result["bs_behaviors"]
    return [result["bs_behavior"]]


def reader_inventory(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Describe modeled Ambient-IoT readers without assigning cellular transport."""

    stations = result.get("base_stations")
    if stations is None:
        stations = [result["base_station"]]
    rows = []
    seen = set()
    for station in stations:
        model_id = int(station.id)
        identity = reader_id(model_id)
        if identity in seen:
            raise ValueError(f"duplicate Ambient-IoT reader identity: {identity}")
        seen.add(identity)
        rows.append(
            {
                "reader_id": identity,
                "model_reader_id": model_id,
                "x": float(station.x),
                "y": float(station.y),
            }
        )
    return rows


def decoded_observations(result: dict[str, Any]) -> list[dict[str, Any]]:
    """Return every successful reader decode before delivery/deduplication.

    Observations remain transport-neutral: they carry tag, reader, timing and
    RF/decode lineage, but no UE, PDU-session, MQTT or N6 ownership.

    The returned order preserves the current reader/packet traversal order so
    later compatibility selection can reproduce the legacy first-seen tie rule.
    """

    names = result["node_names"]
    observations: list[dict[str, Any]] = []
    observation_index = 0
    for behavior in _behaviors(result):
        behavior_reader_id = reader_id(behavior.id)
        for packet in behavior.rx_packets:
            if (
                packet.collided
                or not packet.matched
                or packet.payload_type != "data"
                or packet.event_id is None
            ):
                continue
            if int(packet.bs_id) != int(behavior.id):
                raise ValueError(
                    "decoded packet reader identity differs from its reader"
                )
            if packet.generated_ms is None or packet.decode_available_ms is None:
                raise ValueError("decoded data lacks generation/decode timing")
            if (
                not packet.generated_ms
                <= packet.start_ms
                <= packet.end_ms
                <= packet.decode_available_ms
            ):
                raise ValueError("invalid generated/transmitted/decoded chronology")

            device = names[packet.node_id]
            observations.append(
                {
                    "schema_version": DECODED_OBSERVATION_SCHEMA_VERSION,
                    "observation_index": observation_index,
                    "event_id": packet.event_id,
                    "device_id": device,
                    "model_device_id": int(packet.node_id),
                    "reader_id": behavior_reader_id,
                    "model_reader_id": int(packet.bs_id),
                    "sequence": packet.sequence,
                    "value": packet.payload,
                    "timing": {
                        "generated_time_ms": packet.generated_ms,
                        "transmission_start_ms": packet.start_ms,
                        "transmission_end_ms": packet.end_ms,
                        "decode_time_ms": packet.decode_available_ms,
                        "generated_time_s": round(packet.generated_ms / 1000, 9),
                        "transmission_start_s": round(packet.start_ms / 1000, 9),
                        "transmission_end_s": round(packet.end_ms / 1000, 9),
                        "decode_time_s": round(packet.decode_available_ms / 1000, 9),
                    },
                    "radio": {
                        "slot_id": packet.slot_id,
                        "rssi_dbm": packet.rssi_dbm,
                        "sinr_db": packet.sinr_db,
                        "interference_w": packet.interference_w,
                        "residual_w": packet.residual_w,
                        "sector_idx": packet.sector_idx,
                        "subcarrier_shift": packet.subcarrier_shift,
                        "outcome": packet.outcome,
                        "decode_stage": packet.decode_stage,
                    },
                }
            )
            observation_index += 1
    return observations
