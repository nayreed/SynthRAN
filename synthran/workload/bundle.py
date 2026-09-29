"""Immutable workload bundles and event identity validation."""

from __future__ import annotations

import hashlib
import json
import math
import shutil
from pathlib import Path


MANIFEST = "source-manifest.json"


def canonical(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_events(path):
    events, identifiers = [], set()
    previous = -math.inf
    with Path(path).open(encoding="utf-8") as stream:
        for line in stream:
            if not line.strip():
                continue
            event = json.loads(line)
            for field in ("event_id", "device", "topic", "payload"):
                if not isinstance(event.get(field), str) or not event[field]:
                    raise ValueError(f"trace event requires {field}")
            offset = event.get("time_offset_s")
            if (
                not isinstance(offset, (float, int))
                or not math.isfinite(offset)
                or offset < 0
                or offset < previous
            ):
                raise ValueError(
                    "trace offsets must be finite, nonnegative and nondecreasing"
                )
            payload = json.loads(event["payload"])
            if (
                payload.get("event_id") != event["event_id"]
                or payload.get("device") != event["device"]
            ):
                raise ValueError(
                    "trace identity does not match the serialized MQTT payload"
                )
            if event["event_id"] in identifiers:
                raise ValueError("trace event IDs must be unique")
            if (
                "payload_sha256" in event
                and hashlib.sha256(event["payload"].encode()).hexdigest()
                != event["payload_sha256"]
            ):
                raise ValueError("trace payload checksum mismatch")
            identifiers.add(event["event_id"])
            previous = offset
            events.append(event)
    return events


def write_manifest(directory, metadata):
    directory = Path(directory)
    files = {
        str(path.relative_to(directory)): digest(path)
        for path in sorted(directory.rglob("*"))
        if path.is_file() and path.name != MANIFEST
    }
    schema_version = metadata.get("schema_version", 1)
    manifest = {**metadata, "schema_version": schema_version, "files": files}
    manifest["bundle_sha256"] = hashlib.sha256(canonical(manifest)).hexdigest()
    (directory / MANIFEST).write_bytes(canonical(manifest) + b"\n")
    return manifest


def validate_bundle(directory):
    from synthran.composition.readers import CELLULAR_READER_MODE

    directory = Path(directory).resolve()
    manifest = json.loads((directory / MANIFEST).read_text(encoding="utf-8"))
    expected_digest = manifest.pop("bundle_sha256", None)
    schema_version = manifest.get("schema_version")
    if (
        schema_version not in {1, 2}
        or hashlib.sha256(canonical(manifest)).hexdigest() != expected_digest
    ):
        raise ValueError("workload manifest failed its integrity check")
    manifest["bundle_sha256"] = expected_digest
    if (
        "events.jsonl" not in manifest["files"]
        or "resolved-scenario.yml" not in manifest["files"]
    ):
        raise ValueError("workload bundle lacks required evidence")
    for name, checksum in manifest["files"].items():
        path = directory / name
        if (
            Path(name).is_absolute()
            or ".." in Path(name).parts
            or path.is_symlink()
            or not path.resolve().is_relative_to(directory)
        ):
            raise ValueError("bundle contains an unsafe artifact path")
        if not path.is_file() or digest(path) != checksum:
            raise ValueError(f"bundle artifact checksum mismatch: {name}")
    events = read_events(directory / "events.jsonl")
    horizon = manifest["duration_seconds"]
    if (
        not math.isfinite(horizon)
        or horizon <= 0
        or any(event["time_offset_s"] >= horizon for event in events)
    ):
        raise ValueError("bundle horizon does not cover its events")
    if len(events) != manifest["event_count"]:
        raise ValueError("bundle event count mismatch")
    if schema_version == 1:
        sensor_gateways = manifest.get("sensor_gateways")
        if not isinstance(sensor_gateways, dict):
            raise ValueError("legacy workload manifest lacks sensor_gateways")
        for event in events:
            if sensor_gateways.get(event["device"]) != event.get(
                "gateway", event["device"]
            ):
                raise ValueError("trace sensor/gateway mapping differs from its manifest")
    else:
        if manifest.get("composition_mode") != CELLULAR_READER_MODE:
            raise ValueError("composed workload manifest has an invalid composition mode")
        reader_ues = manifest.get("reader_ues")
        if not isinstance(reader_ues, dict) or not reader_ues:
            raise ValueError("composed workload manifest lacks reader_ues")
        for event in events:
            reader = event.get("reader_id")
            expected_ue = reader_ues.get(reader)
            if expected_ue is None:
                raise ValueError("trace reader has no composed UE mapping in its manifest")
            if event.get("gateway") != expected_ue:
                raise ValueError("trace compatibility gateway differs from reader→UE mapping")
            cellular = event.get("cellular")
            if not isinstance(cellular, dict) or cellular.get("ue") != expected_ue:
                raise ValueError("trace cellular UE differs from reader→UE mapping")
    return manifest


def _copy_bundle(source, destination, manifest):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if destination == source or destination.is_relative_to(source):
        raise ValueError("output must be outside the source bundle")
    if destination.exists() and any(destination.iterdir()):
        raise ValueError("refusing to overwrite an existing workload bundle")
    destination.mkdir(parents=True, exist_ok=True)
    for name in [*manifest["files"], MANIFEST]:
        target = destination / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / name, target)


def import_bundle(source, destination, scenario):
    from synthran.ambient_iot.scenario import load_scenario
    from synthran.composition.readers import cellular_reader_intent

    manifest = validate_bundle(source)
    configured = load_scenario(scenario)
    intent = cellular_reader_intent(configured)
    if manifest["schema_version"] == 1:
        if intent is not None:
            raise ValueError(
                "legacy prepared workload cannot satisfy cellular reader composition"
            )
        mapping = {
            name: device["gateway"] for name, device in configured["devices"].items()
        }
        if mapping != manifest["sensor_gateways"]:
            raise ValueError(
                "prepared workload sensor/gateway mapping differs from the requested scenario"
            )
    else:
        if intent is None:
            raise ValueError(
                "composed prepared workload requires cellular reader composition"
            )
        mapping = {
            reader: binding["ue"] for reader, binding in intent["bindings"].items()
        }
        if mapping != manifest["reader_ues"]:
            raise ValueError(
                "prepared workload reader/UE mapping differs from the requested scenario"
            )
    mqtt = configured["mqtt"]
    for field in ("qos", "payload_bytes", "topic_prefix"):
        if mqtt.get(field) != manifest["mqtt"].get(field):
            raise ValueError(
                f"prepared workload MQTT {field} differs from the requested scenario"
            )
    _copy_bundle(source, destination, manifest)
    return Path(destination) / "events.jsonl"
