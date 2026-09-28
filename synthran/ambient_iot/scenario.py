# Copyright 2026 Rezwan Ahmad Nayreed
# SPDX-License-Identifier: Apache-2.0

"""Load reusable Ambient-IoT scenarios without the legacy campaign controller.

This module intentionally preserves the current scenario behavior while issue
#122 retires the experiment product surface. In particular, the transitional
``device.gateway -> deployment.ues`` compatibility rule remains here until
Gates 2-3 replace it with explicit reader identity and Cellular Ambient-IoT
Reader composition.
"""

from __future__ import annotations

from pathlib import Path
import re

import yaml

from synthran.composition.readers import cellular_reader_intent
from synthran.scenario import load_scenario as load_testbed

REQUIRED_SECTIONS = ("model", "mqtt", "devices")
OPTIONAL_SECTIONS = ("measurement", "composition")
SCENARIO_SECTIONS = REQUIRED_SECTIONS + OPTIONAL_SECTIONS
_SAFE_DEVICE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def scenario_settings(scenario: dict) -> dict:
    """Return the portable Ambient-IoT/workload sections from a scenario."""

    return {key: scenario[key] for key in SCENARIO_SECTIONS if key in scenario}


def _apply_settings(data: dict, settings: dict) -> None:
    if not isinstance(settings, dict):
        raise ValueError("experiment settings must be a mapping")
    for key in REQUIRED_SECTIONS:
        if key not in settings:
            raise ValueError(f"experiment settings require mapping: {key}")
        data[key] = settings[key]
    for key in OPTIONAL_SECTIONS:
        data.pop(key, None)
        if key in settings:
            data[key] = settings[key]


def load_scenario(path: str | Path) -> dict:
    """Load an Ambient-IoT scenario, optionally wrapped by a testbed scenario.

    The loader is platform-owned rather than campaign-owned. Legacy scenarios
    retain sensor→gateway compatibility. Versioned composition scenarios use
    explicit reader→UE intent and cannot also declare sensor gateways.
    """

    source = Path(path).resolve()
    raw = yaml.safe_load(source.read_text(encoding="utf-8"))
    data = load_testbed(source) if isinstance(raw, dict) and "deployment" in raw else raw
    if not isinstance(data, dict):
        raise ValueError("experiment scenario must be a mapping")

    # Transitional compatibility for legacy accepted-testbed experiment wrappers.
    experiment_config = data.get("experiment", {}).get("config")
    if experiment_config:
        source = Path(experiment_config)
        settings = yaml.safe_load(source.read_text(encoding="utf-8"))
        _apply_settings(data, settings)

    for section in REQUIRED_SECTIONS:
        if not isinstance(data.get(section), dict):
            raise ValueError(f"experiment requires mapping: {section}")
    if "measurement" in data and not isinstance(data["measurement"], dict):
        raise ValueError("experiment measurement must be a mapping")

    intent = cellular_reader_intent(data)
    ues = data.get("deployment", {}).get("ues", data.get("gateways", []))
    if not data["devices"]:
        raise ValueError("devices must define at least one sensor")
    for name, device in data["devices"].items():
        if (
            not isinstance(name, str)
            or not _SAFE_DEVICE_NAME.fullmatch(name)
            or not isinstance(device, dict)
        ):
            raise ValueError("devices must map safe sensor names to configurations")
        if intent is None:
            gateway = device.get("gateway", name if name in ues else None)
            if gateway not in ues:
                raise ValueError(f"sensor {name!r} requires a gateway from deployment.ues")
            device["gateway"] = gateway

    if intent is not None:
        if not isinstance(data.get("deployment"), dict):
            raise ValueError("cellular reader composition requires a deployment scenario")
        selected = set(data["deployment"].get("ues", []))
        referenced = {binding["ue"] for binding in intent["bindings"].values()}
        missing = sorted(referenced - selected)
        if missing:
            raise ValueError(
                "cellular reader composition references UE(s) outside deployment.ues: "
                + ", ".join(missing)
            )

    data["_source_directory"] = str(source.parent)

    trace = data["model"].get("energy", {}).get("trace")
    if trace and not str(trace).startswith("builtin:"):
        data["model"]["energy"]["trace"] = str((source.parent / trace).resolve())

    for device in data["devices"].values():
        trace = device.get("energy", {}).get("trace")
        if trace and not str(trace).startswith("builtin:"):
            device["energy"]["trace"] = str((source.parent / trace).resolve())

    return data
