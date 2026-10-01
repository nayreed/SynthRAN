"""Decoded Ambient-IoT observation contracts."""

from __future__ import annotations

from types import SimpleNamespace

from synthran.ambient_iot.observations import (
    DECODED_OBSERVATION_SCHEMA_VERSION,
    decoded_observations,
    reader_inventory,
)


def packet(**overrides):
    values = {
        "collided": False,
        "matched": True,
        "payload_type": "data",
        "event_id": "event-1",
        "generated_ms": 10.0,
        "start_ms": 12.0,
        "end_ms": 15.0,
        "decode_available_ms": 20.0,
        "node_id": 0,
        "payload": 137,
        "sequence": 4,
        "slot_id": "rx-0",
        "rssi_dbm": -72.0,
        "sinr_db": 8.5,
        "interference_w": 1e-12,
        "residual_w": 2e-10,
        "sector_idx": 1,
        "subcarrier_shift": 0,
        "outcome": "decoded",
        "decode_stage": 0,
        "bs_id": 0,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def behavior(identity, packets):
    return SimpleNamespace(id=identity, rx_packets=packets)


def expect_value_error(function, fragment):
    try:
        function()
    except ValueError as exc:
        assert fragment in str(exc), exc
    else:
        raise AssertionError(f"expected ValueError containing {fragment!r}")


def main():
    first = packet(bs_id=0, decode_available_ms=20.0, rssi_dbm=-70.0)
    second = packet(
        bs_id=1,
        decode_available_ms=18.0,
        rssi_dbm=-80.0,
        slot_id="rx-1",
    )
    collided = packet(event_id="event-collision", collided=True)
    unmatched = packet(event_id="event-unmatched", matched=False)
    result = {
        "node_names": {0: "tag-001"},
        "bs_behavior": behavior(0, [first, collided, unmatched]),
        "bs_behaviors": [
            behavior(0, [first, collided, unmatched]),
            behavior(1, [second]),
        ],
        "base_station": SimpleNamespace(id=0, x=0.0, y=0.0),
        "base_stations": [
            SimpleNamespace(id=0, x=0.0, y=0.0),
            SimpleNamespace(id=1, x=10.0, y=0.0),
        ],
    }

    observations = decoded_observations(result)
    assert len(observations) == 2, observations
    assert [row["reader_id"] for row in observations] == ["reader-0", "reader-1"]
    assert {row["event_id"] for row in observations} == {"event-1"}
    assert {row["device_id"] for row in observations} == {"tag-001"}
    assert {row["model_device_id"] for row in observations} == {0}
    assert [row["observation_index"] for row in observations] == [0, 1]
    assert all(
        row["schema_version"] == DECODED_OBSERVATION_SCHEMA_VERSION
        for row in observations
    )

    for row in observations:
        timing = row["timing"]
        assert timing["generated_time_ms"] == 10.0
        assert timing["transmission_start_ms"] == 12.0
        assert timing["transmission_end_ms"] == 15.0
        assert timing["generated_time_s"] <= timing["transmission_start_s"]
        assert timing["transmission_start_s"] <= timing["transmission_end_s"]
        assert timing["transmission_end_s"] <= timing["decode_time_s"]
        assert row["radio"]["decode_stage"] == 0
        assert "gateway" not in row
        assert "topic" not in row
        assert "mqtt" not in row
        assert "ue" not in row
        assert "pdu_session" not in row

    readers = reader_inventory(result)
    assert readers == [
        {"reader_id": "reader-0", "model_reader_id": 0, "x": 0.0, "y": 0.0},
        {"reader_id": "reader-1", "model_reader_id": 1, "x": 10.0, "y": 0.0},
    ], readers

    invalid_time = {
        "node_names": {0: "tag-001"},
        "bs_behavior": behavior(
            0,
            [packet(bs_id=0, generated_ms=20.0, start_ms=12.0)],
        ),
    }
    expect_value_error(
        lambda: decoded_observations(invalid_time),
        "invalid generated/transmitted/decoded chronology",
    )

    wrong_reader = {
        "node_names": {0: "tag-001"},
        "bs_behavior": behavior(0, [packet(bs_id=1)]),
    }
    expect_value_error(
        lambda: decoded_observations(wrong_reader),
        "reader identity differs",
    )

    duplicate_readers = {
        "base_station": SimpleNamespace(id=0, x=0.0, y=0.0),
        "base_stations": [
            SimpleNamespace(id=0, x=0.0, y=0.0),
            SimpleNamespace(id=0, x=10.0, y=0.0),
        ],
    }
    expect_value_error(
        lambda: reader_inventory(duplicate_readers),
        "duplicate Ambient-IoT reader identity",
    )

    print("Ambient-IoT decoded observation contract OK")


def test_decoded_observation_contract():
    main()


if __name__ == "__main__":
    main()
