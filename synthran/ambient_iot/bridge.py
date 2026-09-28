# Copyright 2026 Rezwan Ahmad Nayreed
# SPDX-License-Identifier: Apache-2.0

"""Compatibility adapter from decoded reader observations to MQTT workload events."""

from __future__ import annotations

import hashlib
import json

from synthran.composition.readers import cellular_reader_intent

from .delivery import DEFAULT_DELIVERY_POLICY, select_observations
from .observations import decoded_observations


def events_from_observations(observations, scenario, *, policy=DEFAULT_DELIVERY_POLICY):
    """Serialize selected Ambient-IoT observations into the legacy workload shape."""

    prefix = scenario["mqtt"].get("topic_prefix", "synthran")
    requested_bytes = int(scenario["mqtt"].get("payload_bytes", 0))
    intent = cellular_reader_intent(scenario)
    reader_ues = (
        {reader: binding["ue"] for reader, binding in intent["bindings"].items()}
        if intent is not None
        else None
    )
    events = []
    for observation in select_observations(observations, policy=policy):
        device = observation["device_id"]
        timing = observation["timing"]
        radio = observation["radio"]
        generated = timing["generated_time_s"]
        decoded = timing["decode_time_s"]
        payload = {
            "event_id": observation["event_id"],
            "device": device,
            "sequence": observation["sequence"],
            "generated_time_s": generated,
            "value": observation["value"],
            "ambient_outcome": radio["outcome"],
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        if requested_bytes:
            missing = requested_bytes - len(encoded.encode("utf-8"))
            if missing < 0:
                raise ValueError(
                    f"payload_bytes={requested_bytes} cannot hold event metadata"
                )
            encoded += " " * missing
        reader = observation["reader_id"]
        if reader_ues is None:
            gateway = scenario["devices"][device].get("gateway", device)
            cellular = None
        else:
            gateway = reader_ues.get(reader)
            if gateway is None:
                raise ValueError(
                    f"selected reader {reader!r} has no cellular composition binding"
                )
            cellular = {
                "ue": gateway,
                "binding_authority": "reader_composition_intent",
            }
        event = {
            "time_offset_s": decoded,
            "generated_time_s": generated,
            "decode_time_s": decoded,
            "device": device,
            "reader_id": reader,
            # Transitional compatibility alias consumed by the retiring runtime.
            # In composition mode this is derived from reader→UE intent, never
            # from the sensor configuration.
            "gateway": gateway,
            "sequence": observation["sequence"],
            "topic": f"{prefix}/{device}",
            "payload": encoded,
            "payload_sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
            "event_id": observation["event_id"],
            "ambient_iot": {
                "rssi_dbm": radio["rssi_dbm"],
                "sector_idx": radio["sector_idx"],
                "subcarrier_shift": radio["subcarrier_shift"],
                "outcome": radio["outcome"],
                "decode_stage": radio["decode_stage"],
            },
        }
        if cellular is not None:
            event["cellular"] = cellular
        events.append(event)
    return events


def decoded_events(
    result,
    scenario,
    *,
    observations=None,
    policy=DEFAULT_DELIVERY_POLICY,
):
    """Return legacy workload events from the explicit decoded-observation seam."""

    if observations is None:
        observations = decoded_observations(result)
    return events_from_observations(observations, scenario, policy=policy)
