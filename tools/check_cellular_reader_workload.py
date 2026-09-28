#!/usr/bin/env python3
"""End-to-end contract for reader-selected workload routing and bundle v2."""

from __future__ import annotations

import json
import tempfile
from copy import deepcopy
from pathlib import Path

import yaml

from synthran.ambient_iot.bridge import events_from_observations
from synthran.ambient_iot.scenario import load_scenario
from synthran.composition.readers import CELLULAR_READER_MODE
from synthran.workload.bundle import (
    import_bundle,
    transform_bundle,
    validate_bundle,
    write_manifest,
)


ROOT = Path(__file__).resolve().parents[1]


def expect_failure(action, fragment):
    try:
        action()
    except ValueError as exc:
        assert fragment in str(exc), exc
    else:
        raise AssertionError(f"expected failure containing {fragment!r}")


def scenario():
    return {
        "deployment": {
            "core": "oai",
            "ran": "oai",
            "platform": "rfsim",
            "nodes": {"core": "sopnode-f2", "ran": "sopnode-f3"},
            "network_profile": "default",
            "ues": ["uesim01", "uesim02"],
            "ue_slices": {"uesim01": "slice1", "uesim02": "slice2"},
            "reservation": {"mode": "disabled", "host_preparation": "preserve"},
        },
        "model": {},
        "mqtt": {
            "qos": 1,
            "payload_bytes": 0,
            "topic_prefix": "synthran",
        },
        "devices": {"tag-001": {}, "tag-002": {}},
        "composition": {
            "schema_version": 1,
            "cellular_readers": {
                "bindings": {
                    "reader-0": {"ue": "uesim01"},
                    "reader-1": {"ue": "uesim02"},
                }
            },
        },
    }


def observation(event_id, device, reader, index, decode_ms):
    return {
        "schema_version": 1,
        "observation_index": index,
        "event_id": event_id,
        "device_id": device,
        "model_device_id": index,
        "reader_id": reader,
        "model_reader_id": int(reader.rsplit("-", 1)[1]),
        "sequence": index + 1,
        "value": 100 + index,
        "timing": {
            "generated_time_ms": 10.0,
            "transmission_start_ms": 12.0,
            "transmission_end_ms": 15.0,
            "decode_time_ms": decode_ms,
            "generated_time_s": 0.01,
            "transmission_start_s": 0.012,
            "transmission_end_s": 0.015,
            "decode_time_s": decode_ms / 1000.0,
        },
        "radio": {
            "slot_id": f"slot-{index}",
            "rssi_dbm": -60.0 - index,
            "sinr_db": 8.0,
            "interference_w": 1e-12,
            "residual_w": 1e-10,
            "sector_idx": 0,
            "subcarrier_shift": 0,
            "outcome": "decoded",
            "decode_stage": 0,
        },
    }


def write_scenario(path, value):
    path.write_text(yaml.safe_dump(value, sort_keys=False), encoding="utf-8")


def write_events(path, events):
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for event in events:
            stream.write(json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n")


def main():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        source_scenario = root / "scenario.yml"
        requested = scenario()
        write_scenario(source_scenario, requested)

        loaded = load_scenario(source_scenario)
        assert all("gateway" not in device for device in loaded["devices"].values())

        mixed = scenario()
        mixed["devices"]["tag-001"]["gateway"] = "uesim01"
        mixed_path = root / "mixed.yml"
        write_scenario(mixed_path, mixed)
        expect_failure(lambda: load_scenario(mixed_path), "competing authorities")

        outside = scenario()
        outside["composition"]["cellular_readers"]["bindings"]["reader-1"] = {"ue": "uesim03"}
        outside_path = root / "outside.yml"
        write_scenario(outside_path, outside)
        expect_failure(lambda: load_scenario(outside_path), "outside deployment.ues")

        observations = [
            observation("event-a", "tag-001", "reader-0", 0, 20.0),
            observation("event-b", "tag-001", "reader-1", 1, 30.0),
        ]
        events = events_from_observations(observations, loaded)
        assert [event["gateway"] for event in events] == ["uesim01", "uesim02"]
        assert [event["cellular"]["ue"] for event in events] == ["uesim01", "uesim02"]
        assert all(event["cellular"]["binding_authority"] == "reader_composition_intent" for event in events)
        assert all("reader_id" not in json.loads(event["payload"]) for event in events)

        bundle = root / "bundle"
        bundle.mkdir()
        write_events(bundle / "events.jsonl", events)
        write_scenario(bundle / "resolved-scenario.yml", loaded)
        manifest = write_manifest(
            bundle,
            {
                "schema_version": 2,
                "duration_seconds": 1.0,
                "event_count": len(events),
                "seed": 1,
                "composition_mode": CELLULAR_READER_MODE,
                "reader_ues": {"reader-0": "uesim01", "reader-1": "uesim02"},
                "devices": ["tag-001", "tag-002"],
                "mqtt": loaded["mqtt"],
                "transformation": {"variant": "native", "generation_age_valid": True},
                "implementation": {},
                "model_contract": "ci",
            },
        )
        assert manifest["schema_version"] == 2
        validated = validate_bundle(bundle)
        assert validated["reader_ues"] == {"reader-0": "uesim01", "reader-1": "uesim02"}
        assert "sensor_gateways" not in validated

        imported = root / "imported"
        import_bundle(bundle, imported, source_scenario)
        assert validate_bundle(imported)["schema_version"] == 2

        changed = scenario()
        changed["composition"]["cellular_readers"]["bindings"] = {
            "reader-0": {"ue": "uesim02"},
            "reader-1": {"ue": "uesim01"},
        }
        changed_path = root / "changed.yml"
        write_scenario(changed_path, changed)
        expect_failure(
            lambda: import_bundle(bundle, root / "rejected", changed_path),
            "reader/UE mapping differs",
        )

        transformed = root / "transformed"
        transform_bundle(bundle, transformed, "native")
        transformed_manifest = validate_bundle(transformed)
        assert transformed_manifest["schema_version"] == 2
        assert transformed_manifest["reader_ues"] == validated["reader_ues"]

        wrong_bundle = root / "wrong-bundle"
        wrong_bundle.mkdir()
        write_events(wrong_bundle / "events.jsonl", events)
        write_scenario(wrong_bundle / "resolved-scenario.yml", loaded)
        write_manifest(
            wrong_bundle,
            {
                "schema_version": 2,
                "duration_seconds": 1.0,
                "event_count": len(events),
                "composition_mode": CELLULAR_READER_MODE,
                "reader_ues": {"reader-0": "uesim02", "reader-1": "uesim01"},
                "devices": ["tag-001", "tag-002"],
                "mqtt": loaded["mqtt"],
                "transformation": {"variant": "native", "generation_age_valid": True},
            },
        )
        expect_failure(
            lambda: validate_bundle(wrong_bundle),
            "compatibility gateway differs",
        )

    print("Cellular reader workload routing contract OK")


if __name__ == "__main__":
    main()
