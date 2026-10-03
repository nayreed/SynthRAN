"""Shared Ambient-IoT source-test scenario fixture."""

from __future__ import annotations

from pathlib import Path

import yaml

from tests.fixtures.cellular_reader_workload import scenario as cellular_reader_scenario

ROOT = Path(__file__).resolve().parents[2]


def scenario():
    value = yaml.safe_load((ROOT / "synthran/configs/reference.yml").read_text())
    value["deployment"] = cellular_reader_scenario()["deployment"]
    value["model"]["seed"] = 4242
    value["model"]["duration_seconds"] = 3.5
    value["model"].pop("duration_ms", None)
    value["model"]["energy"] = {
        "mode": "always_powered",
        "source": "trace",
        "constant_power_w": 0.0,
        "repeat": False,
    }
    value["model"]["controller"]["max_startup_time_ms"] = 0
    value["devices"] = {
        "tag-1": {
            "energy_mode": "always_powered",
            "sensing_interval_ms": 500,
            "sensing_phase_ms": 100,
            "x": 10,
            "y": 0,
        }
    }
    value["composition"] = {
        "schema_version": 1,
        "cellular_readers": {
            "bindings": {"reader-0": {"ue": value["deployment"]["ues"][0]}}
        },
    }
    return value
