# Copyright 2026 Rezwan Ahmad Nayreed
# SPDX-License-Identifier: Apache-2.0

"""Read-only reader-to-service path planning contracts."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from synthran.core.hashing import content_hash
from synthran.core.jsonio import dumps_document, write_text_atomic
from synthran.agents.route import validate_path
from synthran.services.mqtt import seal_mqtt_service_endpoint
from synthran.core.errors import run_command

PATH_PLAN_SCHEMA_VERSION = 1


def _read_object(path: str | Path, label: str) -> dict[str, Any]:
    source = Path(path)
    try:
        value = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} is unreadable: {source}: {exc}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a JSON object")
    return value


def _write_object(path: str | Path, value: dict[str, Any]) -> Path:
    destination = Path(path)
    write_text_atomic(destination, dumps_document(value))
    return destination


def build_reader_path_plan(
    executions: dict[str, Any],
    service: dict[str, Any],
) -> dict[str, Any]:
    """Build one immutable, unverified path per unique live UE execution."""

    if executions.get("schema_version") != 1:
        raise ValueError("unsupported live reader execution schema")
    if service.get("schema_version") != 1 or service.get("kind") != "mqtt":
        raise ValueError("unsupported service endpoint schema")
    if service.get("local_binding_verified") is not True:
        raise ValueError("service endpoint is not locally bound and verified")
    deployment_hash = executions.get("deployment_hash")
    composition_hash = executions.get("composition_hash")
    if service.get("deployment_hash") != deployment_hash:
        raise ValueError("service endpoint belongs to another deployment")
    if service.get("composition_hash") != composition_hash:
        raise ValueError("service endpoint belongs to another reader composition")
    execution_hash = executions.get("execution_hash")
    service_hash = service.get("service_hash")
    unsigned_executions = {
        key: value for key, value in executions.items() if key != "execution_hash"
    }
    if execution_hash != content_hash(unsigned_executions):
        raise ValueError("live reader execution graph failed its integrity check")
    unsigned_service = {
        key: value
        for key, value in service.items()
        if key not in {"service_hash", "observed_at"}
    }
    if service_hash != content_hash(unsigned_service):
        raise ValueError("sealed service endpoint failed its integrity check")
    if not isinstance(execution_hash, str) or not execution_hash:
        raise ValueError("live reader execution graph has no execution_hash")
    if not isinstance(service_hash, str) or not service_hash:
        raise ValueError("service endpoint has no service_hash")
    endpoint = service.get("endpoint")
    if not isinstance(endpoint, dict):
        raise ValueError("service endpoint record is missing")

    paths: dict[bytes, dict[str, Any]] = {}
    readers = executions.get("readers")
    if not isinstance(readers, list) or not readers:
        raise ValueError("live reader execution graph has no readers")
    seen_readers = set()
    seen_sessions = {}
    for execution in readers:
        if not isinstance(execution, dict):
            raise ValueError("live reader execution entry must be a mapping")
        live = execution.get("live")
        ue = execution.get("ue")
        session = execution.get("session")
        if not all(isinstance(item, dict) for item in (live, ue, session)):
            raise ValueError("live reader execution entry is incomplete")
        execution_location = live.get("execution")
        if not isinstance(execution_location, dict):
            raise ValueError("reader execution has no live placement")
        key = {
            "ue_device": ue.get("device"),
            "session_ref": session.get("session_ref"),
            "source_address": live.get("address"),
            "source_interface": live.get("interface"),
            "execution": execution_location,
            "destination": endpoint,
        }
        encoded = json.dumps(key, sort_keys=True, separators=(",", ":")).encode("utf-8")
        row = paths.get(encoded)
        if row is None:
            row = {
                "path_id": content_hash(key),
                "reader_ids": [],
                "ue_device": ue.get("device"),
                "session_ref": session.get("session_ref"),
                "source": {
                    "address": live.get("address"),
                    "interface": live.get("interface"),
                    "execution": execution_location,
                },
                "destination": {
                    "address": endpoint.get("address"),
                    "port": endpoint.get("port"),
                    "protocol": endpoint.get("protocol"),
                },
                "activation": {
                    "required": True,
                    "verified": False,
                    "mutation": None,
                },
            }
            paths[encoded] = row
        reader_id = execution.get("reader_id")
        if not isinstance(reader_id, str) or not reader_id:
            raise ValueError("live reader execution has no reader_id")
        if reader_id in seen_readers:
            raise ValueError("duplicate reader in live execution graph")
        seen_readers.add(reader_id)
        identity = (ue.get("device"), session.get("session_ref"))
        if not all(isinstance(value, str) and value for value in identity):
            raise ValueError("reader has incomplete UE/session identity")
        if identity in seen_sessions and seen_sessions[identity] != encoded:
            raise ValueError("one UE/session has conflicting execution bindings")
        seen_sessions[identity] = encoded
        validate_path(row)
        port = row["destination"]["port"]
        if (
            isinstance(port, bool)
            or not isinstance(port, int)
            or not 1 <= port <= 65535
        ):
            raise ValueError("invalid service port")
        if row["destination"]["protocol"] != "tcp":
            raise ValueError("MQTT path requires TCP")
        row["reader_ids"].append(reader_id)

    document = {
        "schema_version": PATH_PLAN_SCHEMA_VERSION,
        "deployment_hash": deployment_hash,
        "composition_hash": composition_hash,
        "execution_hash": execution_hash,
        "service_hash": service_hash,
        "service_id": service.get("service_id"),
        "paths": list(paths.values()),
    }
    document["path_plan_hash"] = content_hash(document)
    return document


def prepare_path_plan_files(
    *,
    executions_path: str | Path,
    service_intent_path: str | Path,
    service_observation_path: str | Path,
    service_output_path: str | Path,
    plan_output_path: str | Path,
) -> dict[str, Any]:
    """Seal the observed service endpoint and persist the read-only path plan."""

    executions = _read_object(executions_path, "live reader executions")
    intent = _read_object(service_intent_path, "MQTT service intent")
    observation = _read_object(service_observation_path, "MQTT service observation")
    if observation.get("service_id") != intent.get("service_id"):
        raise ValueError("MQTT service observation belongs to another service instance")
    if observation.get("placement_host") != intent.get("placement", {}).get("host"):
        raise ValueError("MQTT service observation came from the wrong host")
    for field in ("port", "protocol", "topic_prefix"):
        if observation.get(field) != intent.get(field):
            raise ValueError(f"MQTT service observation {field} differs from intent")
    service = seal_mqtt_service_endpoint(
        intent,
        resolved_address=observation.get("resolved_address", ""),
        local_addresses=observation.get("local_addresses", []),
    )
    service["observed_at"] = observation.get("observed_at")
    plan = build_reader_path_plan(executions, service)
    _write_object(service_output_path, service)
    _write_object(plan_output_path, plan)
    return plan


def _main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m synthran.execution.path")
    commands = parser.add_subparsers(dest="command", required=True)
    prepare = commands.add_parser("prepare")
    prepare.add_argument("--executions", required=True)
    prepare.add_argument("--service-intent", required=True)
    prepare.add_argument("--service-observation", required=True)
    prepare.add_argument("--service-output", required=True)
    prepare.add_argument("--plan-output", required=True)
    args = parser.parse_args(argv)
    if args.command == "prepare":
        plan = prepare_path_plan_files(
            executions_path=args.executions,
            service_intent_path=args.service_intent,
            service_observation_path=args.service_observation,
            service_output_path=args.service_output,
            plan_output_path=args.plan_output,
        )
        print(
            json.dumps(
                {"path_plan_hash": plan["path_plan_hash"], "paths": len(plan["paths"])}
            )
        )


def main(argv: list[str] | None = None) -> None:
    """Run the command; an expected failure is reported in one line."""
    return run_command(lambda: _main(argv), program="synthran reader path")


if __name__ == "__main__":
    main()
