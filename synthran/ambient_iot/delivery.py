# Copyright 2026 Rezwan Ahmad Nayreed
# SPDX-License-Identifier: Apache-2.0

"""Reader-observation ownership and delivery selection policies."""

from __future__ import annotations

from typing import Any, Iterable

EARLIEST_DECODE = "earliest_decode"
DEFAULT_DELIVERY_POLICY = EARLIEST_DECODE


def _selection_key(observation: dict[str, Any]) -> tuple[float, float, int]:
    timing = observation["timing"]
    radio = observation["radio"]
    return (
        float(timing["decode_time_ms"]),
        -float(radio["rssi_dbm"]),
        int(observation["observation_index"]),
    )


def select_observations(
    observations: Iterable[dict[str, Any]],
    policy: str = DEFAULT_DELIVERY_POLICY,
) -> list[dict[str, Any]]:
    """Select one delivery owner per generated event.

    ``earliest_decode`` is the explicit compatibility policy matching the
    legacy bridge: earliest decode wins; for equal decode time, stronger RSSI
    wins; an exact tie keeps the first reader/packet encountered.
    """

    if policy != EARLIEST_DECODE:
        raise ValueError(f"unsupported Ambient-IoT delivery policy: {policy}")

    best: dict[str, dict[str, Any]] = {}
    for observation in observations:
        event_id = observation["event_id"]
        previous = best.get(event_id)
        if previous is None or _selection_key(observation) < _selection_key(previous):
            best[event_id] = observation

    return sorted(
        best.values(),
        key=lambda item: (
            float(item["timing"]["decode_time_ms"]),
            int(item["model_device_id"]),
            item["event_id"],
        ),
    )
