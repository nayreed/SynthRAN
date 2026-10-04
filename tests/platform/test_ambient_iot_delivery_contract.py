"""Ambient-IoT delivery selection and bridge compatibility contracts."""

from __future__ import annotations

import hashlib
import json
from types import SimpleNamespace

from synthran.ambient_iot.bridge import decoded_events, events_from_observations
from synthran.ambient_iot.delivery import EARLIEST_DECODE, select_observations
from synthran.ambient_iot.observations import decoded_observations


def packet(event_id, *, bs_id, decode_ms, rssi_dbm, value, sequence, **overrides):
    values = {
        "collided": False,
        "matched": True,
        "payload_type": "data",
        "event_id": event_id,
        "generated_ms": 10.0,
        "start_ms": 12.0,
        "end_ms": 15.0,
        "decode_available_ms": decode_ms,
        "node_id": 0,
        "payload": value,
        "sequence": sequence,
        "slot_id": f"rx-{bs_id}",
        "rssi_dbm": rssi_dbm,
        "sinr_db": 8.0,
        "interference_w": 1e-12,
        "residual_w": 2e-10,
        "sector_idx": 0,
        "subcarrier_shift": 0,
        "outcome": "decoded",
        "decode_stage": 0,
        "bs_id": bs_id,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def behavior(identity, packets):
    return SimpleNamespace(id=identity, rx_packets=packets)


def reference_bridge(result, scenario):
    """The bridge algorithm before reader observations, an equivalence oracle."""

    prefix = scenario["mqtt"].get("topic_prefix", "synthran")
    requested_bytes = int(scenario["mqtt"].get("payload_bytes", 0))
    names = result["node_names"]
    best = {}
    for reader in result["bs_behaviors"]:
        for item in reader.rx_packets:
            if (
                item.collided
                or not item.matched
                or item.payload_type != "data"
                or item.event_id is None
            ):
                continue
            if item.generated_ms is None or item.decode_available_ms is None:
                raise ValueError("decoded data lacks generation/decode timing")
            if (
                not item.generated_ms
                <= item.start_ms
                <= item.end_ms
                <= item.decode_available_ms
            ):
                raise ValueError("invalid generated/transmitted/decoded chronology")
            previous = best.get(item.event_id)
            if previous is None or (item.decode_available_ms, -item.rssi_dbm) < (
                previous.decode_available_ms,
                -previous.rssi_dbm,
            ):
                best[item.event_id] = item

    events = []
    for item in sorted(
        best.values(),
        key=lambda value: (value.decode_available_ms, value.node_id, value.event_id),
    ):
        device = names[item.node_id]
        generated = round(item.generated_ms / 1000, 9)
        decoded = round(item.decode_available_ms / 1000, 9)
        payload = {
            "event_id": item.event_id,
            "device": device,
            "sequence": item.sequence,
            "generated_time_s": generated,
            "value": item.payload,
            "ambient_outcome": item.outcome,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        if requested_bytes:
            missing = requested_bytes - len(encoded.encode("utf-8"))
            if missing < 0:
                raise ValueError(
                    f"payload_bytes={requested_bytes} cannot hold event metadata"
                )
            encoded += " " * missing
        events.append(
            {
                "time_offset_s": decoded,
                "generated_time_s": generated,
                "decode_time_s": decoded,
                "device": device,
                "gateway": scenario["devices"][device].get("gateway", device),
                "sequence": item.sequence,
                "topic": f"{prefix}/{device}",
                "payload": encoded,
                "payload_sha256": hashlib.sha256(encoded.encode("utf-8")).hexdigest(),
                "event_id": item.event_id,
                "ambient_iot": {
                    "rssi_dbm": item.rssi_dbm,
                    "sector_idx": item.sector_idx,
                    "subcarrier_shift": item.subcarrier_shift,
                    "outcome": item.outcome,
                    "decode_stage": item.decode_stage,
                },
            }
        )
    return events


def main():
    reader0 = behavior(
        0,
        [
            packet(
                "event-early",
                bs_id=0,
                decode_ms=20.0,
                rssi_dbm=-60.0,
                value=10,
                sequence=1,
            ),
            packet(
                "event-rssi",
                bs_id=0,
                decode_ms=30.0,
                rssi_dbm=-70.0,
                value=20,
                sequence=2,
            ),
            packet(
                "event-tie",
                bs_id=0,
                decode_ms=40.0,
                rssi_dbm=-65.0,
                value=30,
                sequence=3,
            ),
            packet(
                "event-collision",
                bs_id=0,
                decode_ms=50.0,
                rssi_dbm=-50.0,
                value=40,
                sequence=4,
                collided=True,
            ),
        ],
    )
    reader1 = behavior(
        1,
        [
            packet(
                "event-early",
                bs_id=1,
                decode_ms=18.0,
                rssi_dbm=-80.0,
                value=10,
                sequence=1,
            ),
            packet(
                "event-rssi",
                bs_id=1,
                decode_ms=30.0,
                rssi_dbm=-60.0,
                value=20,
                sequence=2,
            ),
            packet(
                "event-tie",
                bs_id=1,
                decode_ms=40.0,
                rssi_dbm=-65.0,
                value=30,
                sequence=3,
            ),
        ],
    )
    result = {
        "node_names": {0: "tag-001"},
        "bs_behavior": reader0,
        "bs_behaviors": [reader0, reader1],
    }
    scenario = {
        "mqtt": {"topic_prefix": "synthran", "payload_bytes": 256},
        "devices": {"tag-001": {"gateway": "gateway-ue-01"}},
    }

    observations = decoded_observations(result)
    assert len(observations) == 6, observations
    selected = select_observations(observations, policy=EARLIEST_DECODE)
    assert [row["event_id"] for row in selected] == [
        "event-early",
        "event-rssi",
        "event-tie",
    ], selected
    assert {row["event_id"]: row["reader_id"] for row in selected} == {
        "event-early": "reader-1",
        "event-rssi": "reader-1",
        "event-tie": "reader-0",
    }

    current = decoded_events(result, scenario)
    direct = events_from_observations(observations, scenario)
    assert current == direct
    frozen = reference_bridge(result, scenario)
    stripped = [
        {key: value for key, value in row.items() if key != "reader_id"}
        for row in current
    ]
    assert stripped == frozen, (stripped, frozen)

    expected_reader = {
        "event-early": "reader-1",
        "event-rssi": "reader-1",
        "event-tie": "reader-0",
    }
    for event in current:
        assert event["reader_id"] == expected_reader[event["event_id"]]
        assert len(event["payload"].encode("utf-8")) == 256
        payload = json.loads(event["payload"])
        assert "reader_id" not in payload
        assert (
            hashlib.sha256(event["payload"].encode()).hexdigest()
            == event["payload_sha256"]
        )

    try:
        select_observations(observations, policy="unknown")
    except ValueError as exc:
        assert "unsupported Ambient-IoT delivery policy" in str(exc), exc
    else:
        raise AssertionError("unknown delivery policy was accepted")

    print("Ambient-IoT delivery compatibility contract OK")


def test_delivery_selection_and_bridge_compatibility():
    main()


if __name__ == "__main__":
    main()
