#!/usr/bin/env python3
"""Accepted-testbed runtime for SynthRAN physical experiments."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import yaml

from synthran.ambient_iot.scenario import load_scenario, scenario_settings as scientific_settings
from synthran.composition.readers import (
    cellular_reader_intent,
    resolve_cellular_readers_for_deployment,
)
from synthran.execution.readers import resolve_live_reader_executions
from synthran.experiments import remap_gateways
from synthran.services.mqtt import (
    build_mqtt_service_intent,
    seal_mqtt_service_endpoint,
)
from synthran.scenario import load_scenario as load_testbed
from synthran.testbed_attachment import (
    attach_active_deployment,
    prove_experiment_eligible,
    requirements_from_deployment,
)

EXPERIMENT_ANSIBLE = ROOT / "synthran/experiment_runtime/ansible"
SERVICE_ANSIBLE = ROOT / "synthran/services/ansible"


def _attachment(requirements: dict | None = None) -> dict:
    """Resolve historical accepted-testbed state without mutating authority state."""

    return attach_active_deployment(requirements)


def _active_private_dir(
    requirements: dict | None = None,
    *,
    expected_deployment_hash: str | None = None,
) -> Path:
    attachment = _attachment(requirements)
    if (
        expected_deployment_hash is not None
        and attachment["deployment_hash"] != expected_deployment_hash
    ):
        raise ValueError(
            "the accepted deployment changed after experiment preparation; "
            "refusing to attach the experiment to different infrastructure"
        )
    private = Path(attachment["private_execution_dir"]).resolve()
    os.environ["SYNTHRAN_PRIVATE_DIR"] = str(private)
    return private


def _configure_source(source: Path) -> dict:
    """Load either a full experiment scenario or standalone scientific settings."""
    raw = yaml.safe_load(source.read_text())
    if not isinstance(raw, dict):
        raise ValueError("experiment configuration must be a mapping")
    if "deployment" in raw:
        return load_scenario(source)

    for section in ("model", "mqtt", "devices"):
        if not isinstance(raw.get(section), dict):
            raise ValueError(f"experiment settings require mapping: {section}")
    if not raw["devices"]:
        raise ValueError("devices must define at least one sensor")

    for name, device in raw["devices"].items():
        if not isinstance(device, dict):
            raise ValueError("devices must map sensor names to configurations")

    intent = cellular_reader_intent(raw)
    if intent is None:
        logical_gateways = []
        for name, device in raw["devices"].items():
            gateway = device.get("gateway", name)
            device["gateway"] = gateway
            if gateway not in logical_gateways:
                logical_gateways.append(gateway)
        raw["deployment"] = {"ues": logical_gateways}
    else:
        # Standalone composed scientific settings retain exact UE references.
        # configure() validates them against the selected deployment and never
        # remaps them positionally.
        raw["deployment"] = {
            "ues": list(
                dict.fromkeys(
                    binding["ue"] for binding in intent["bindings"].values()
                )
            )
        }

    trace = raw["model"].get("energy", {}).get("trace")
    if trace and not str(trace).startswith("builtin:"):
        raw["model"]["energy"]["trace"] = str((source.resolve().parent / trace).resolve())
    for device in raw["devices"].values():
        trace = device.get("energy", {}).get("trace")
        if trace and not str(trace).startswith("builtin:"):
            device["energy"]["trace"] = str((source.resolve().parent / trace).resolve())
    return raw


def configure(config: Path, source: Path) -> None:
    original = _configure_source(source)
    selected = load_testbed(config)
    intent = cellular_reader_intent(original)
    if intent is None:
        remap_gateways(original, selected["deployment"]["ues"])
    else:
        referenced = {binding["ue"] for binding in intent["bindings"].values()}
        selected_ues = set(selected["deployment"]["ues"])
        missing = sorted(referenced - selected_ues)
        if missing:
            raise ValueError(
                "cellular reader composition references UE(s) outside the selected deployment: "
                + ", ".join(missing)
            )
    settings = config.with_name("selected-experiment.yml")
    settings.write_text(
        yaml.safe_dump(scientific_settings(original), sort_keys=False)
    )
    selected["experiment"]["config"] = str(settings.resolve())
    selected.pop("_source_directory", None)
    config.write_text(yaml.safe_dump(selected, sort_keys=False))


def _write_attachment_snapshot(run: Path, attachment: dict) -> None:
    snapshot = {
        key: value
        for key, value in attachment.items()
        if key != "private_execution_dir"
    }
    (run / "accepted-testbed.json").write_text(
        json.dumps(snapshot, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def _write_resolved_cellular_readers(
    run: Path,
    scenario: dict,
    attachment: dict,
) -> Path | None:
    intent = cellular_reader_intent(scenario)
    if intent is None:
        return None

    readers_path = run / "model/ambient_iot/readers.json"
    if not readers_path.is_file():
        raise FileNotFoundError(
            "composed workload has no Ambient-IoT reader inventory"
        )
    reader_document = json.loads(readers_path.read_text(encoding="utf-8"))
    readers = reader_document.get("readers")
    if reader_document.get("schema_version") != 1 or not isinstance(readers, list):
        raise ValueError("Ambient-IoT reader inventory is malformed")

    resolved = resolve_cellular_readers_for_deployment(
        readers,
        scenario,
        attachment["deployment"],
        deployment_hash=attachment["deployment_hash"],
    )
    if resolved is None:
        raise ValueError("cellular reader composition unexpectedly resolved to legacy mode")

    manifest = json.loads((run / "model/source-manifest.json").read_text(encoding="utf-8"))
    if manifest.get("schema_version") != 2:
        raise ValueError("composed workload must use workload manifest schema v2")
    manifest_mapping = manifest.get("reader_ues")
    resolved_mapping = {
        item["reader_id"]: item["cellular"]["ue"]["device"]
        for item in resolved["readers"]
    }
    if manifest_mapping != resolved_mapping:
        raise ValueError(
            "resolved cellular reader mapping differs from the prepared workload"
        )

    path = run / "resolved-cellular-readers.json"
    path.write_text(
        json.dumps(resolved, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


def _validate_resolved_cellular_readers(run: Path, eligible: dict) -> None:
    manifest = json.loads((run / "model/source-manifest.json").read_text(encoding="utf-8"))
    path = run / "resolved-cellular-readers.json"
    if manifest.get("schema_version") == 1:
        if path.exists():
            raise ValueError("legacy workload unexpectedly has cellular reader resolution")
        return
    if manifest.get("schema_version") != 2:
        raise ValueError("unsupported prepared workload manifest schema")
    if not path.is_file():
        raise FileNotFoundError(
            "composed workload has no deployment-bound cellular reader resolution"
        )
    resolved = json.loads(path.read_text(encoding="utf-8"))
    if resolved.get("deployment_hash") != eligible.get("deployment_hash"):
        raise ValueError(
            "cellular reader resolution does not match the freshly eligible deployment"
        )
    if not isinstance(resolved.get("composition_hash"), str) or not resolved["composition_hash"]:
        raise ValueError("cellular reader resolution has no composition hash")


def _write_live_reader_executions(run: Path, eligible: dict) -> Path | None:
    manifest = json.loads(
        (run / "model/source-manifest.json").read_text(encoding="utf-8")
    )
    schema_version = manifest.get("schema_version")
    if schema_version == 1:
        path = run / "resolved-reader-executions.json"
        if path.exists():
            raise ValueError(
                "legacy workload unexpectedly has live reader execution evidence"
            )
        return None
    if schema_version != 2:
        raise ValueError("unsupported prepared workload manifest schema")

    resolved_path = run / "resolved-cellular-readers.json"
    if not resolved_path.is_file():
        raise FileNotFoundError(
            "composed workload has no resolved cellular reader graph"
        )
    evidence_path = Path(str(eligible.get("eligibility_evidence_file", "")))
    if not evidence_path.is_file():
        raise FileNotFoundError(
            "fresh experiment eligibility has no live UE evidence file"
        )
    resolved = json.loads(resolved_path.read_text(encoding="utf-8"))
    live_evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
    executions = resolve_live_reader_executions(resolved, live_evidence)
    if executions.get("deployment_hash") != eligible.get("deployment_hash"):
        raise ValueError(
            "live reader executions differ from the freshly eligible deployment"
        )
    path = run / "resolved-reader-executions.json"
    path.write_text(
        json.dumps(executions, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


def _update_experiment_vars(run: Path, updates: dict) -> None:
    path = run / "experiment-vars.yml"
    current = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(current, dict):
        raise ValueError("experiment-vars.yml must contain a mapping")
    current.update(updates)
    path.write_text(yaml.safe_dump(current, sort_keys=False), encoding="utf-8")


def _seal_mqtt_service(run: Path) -> Path:
    intent_path = run / "mqtt-service-intent.json"
    observation_path = run / "mqtt-service-observation.json"
    if not intent_path.is_file() or not observation_path.is_file():
        raise FileNotFoundError("MQTT service intent/observation evidence is incomplete")
    intent = json.loads(intent_path.read_text(encoding="utf-8"))
    observation = json.loads(observation_path.read_text(encoding="utf-8"))
    if observation.get("service_id") != intent.get("service_id"):
        raise ValueError("MQTT service observation belongs to another service instance")
    if observation.get("placement_host") != intent.get("placement", {}).get("host"):
        raise ValueError("MQTT service observation was collected from the wrong host")
    for field in ("port", "protocol", "topic_prefix"):
        expected = intent.get(field)
        if observation.get(field) != expected:
            raise ValueError(f"MQTT service observation {field} differs from intent")
    sealed = seal_mqtt_service_endpoint(
        intent,
        resolved_address=observation.get("resolved_address", ""),
        local_addresses=observation.get("local_addresses", []),
    )
    sealed["observed_at"] = observation.get("observed_at")
    path = run / "mqtt-service.json"
    if path.is_file():
        existing = json.loads(path.read_text(encoding="utf-8"))
        if existing != sealed:
            raise ValueError(
                "persisted MQTT service authority differs from the independently sealed observation"
            )
    else:
        path.write_text(
            json.dumps(sealed, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
    return path


def _expected_attachment_hash(run: Path) -> str:
    path = run / "accepted-testbed.json"
    if not path.is_file():
        raise FileNotFoundError(
            "experiment run has no accepted-testbed snapshot; prepare the experiment first"
        )
    value = json.loads(path.read_text(encoding="utf-8"))
    deployment_hash = value.get("deployment_hash")
    if not isinstance(deployment_hash, str) or not deployment_hash:
        raise ValueError("accepted-testbed snapshot has no deployment hash")
    return deployment_hash


def prepare(
    config: Path, run: Path, prepared: Path | None, resume: Path | None
) -> None:
    from synthran.runtime import ensure

    ensure("experiment", run / "experiment-bootstrap.log")
    from synthran.mqtt_auth import write_credentials
    from synthran.workload.bundle import import_bundle
    from synthran.workload.trace import generate

    scenario = load_scenario(config)
    run.mkdir(parents=True, exist_ok=True)
    testbed = load_testbed(config)
    requirements = requirements_from_deployment(testbed["deployment"])
    attachment = _attachment(requirements)
    private = Path(attachment["private_execution_dir"]).resolve()
    os.environ["SYNTHRAN_PRIVATE_DIR"] = str(private)
    _write_attachment_snapshot(run, attachment)
    write_credentials(private)

    settings = run / "experiment-input.yml"
    settings.write_text(
        yaml.safe_dump(scientific_settings(scenario), sort_keys=False)
    )
    testbed["experiment"]["config"] = str(settings.resolve())
    testbed.pop("_source_directory", None)
    config.write_text(yaml.safe_dump(testbed, sort_keys=False))
    snapshot = run / "experiment-scenario.yml"
    scenario.pop("_source_directory", None)
    scenario.pop("experiment", None)
    snapshot.write_text(yaml.safe_dump(scenario, sort_keys=False))
    if resume:
        prepared = resume / "model"
    if prepared:
        import_bundle(prepared, run / "model", snapshot)
    else:
        generate(snapshot, run / "model")
    cellular_reader_resolution = _write_resolved_cellular_readers(
        run,
        scenario,
        attachment,
    )
    for relative in (
        "__init__.py",
        "cli.py",
        "workload/__init__.py",
        "workload/replay.py",
        "workload/bundle.py",
        "workload/cleanup.py",
    ):
        destination = run / "runtime/synthran" / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "synthran" / relative, destination)
    mqtt = scenario["mqtt"]
    manifest = json.loads((run / "model/source-manifest.json").read_text())
    composition_hash = None
    if cellular_reader_resolution is not None:
        composition_hash = json.loads(
            cellular_reader_resolution.read_text(encoding="utf-8")
        )["composition_hash"]
    service_id = "mqtt-" + hashlib.sha256(
        str(run.resolve()).encode("utf-8")
    ).hexdigest()[:12]
    service_intent = build_mqtt_service_intent(
        mqtt,
        attachment["deployment"],
        service_id=service_id,
        deployment_hash=attachment["deployment_hash"],
        workload_schema_version=int(manifest["schema_version"]),
        composition_hash=composition_hash,
    )
    service_intent_path = run / "mqtt-service-intent.json"
    service_intent_path.write_text(
        json.dumps(service_intent, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    variables = {
        "run_dir": str(run),
        "mqtt_start_delay_seconds": mqtt.get("start_delay_seconds", 30),
        "mqtt_broker_address": mqtt.get("broker_address"),
        "mqtt_port": mqtt.get("port", 1883),
        "mqtt_qos": mqtt.get("qos", 1),
        "mqtt_topic_prefix": mqtt.get("topic_prefix", "synthran"),
        "mqtt_drain_seconds": mqtt.get("drain_seconds", 60),
        "mqtt_max_inflight": mqtt.get("max_inflight", 20),
        "mqtt_max_queued": mqtt.get("max_queued", 10000),
        "synthran_replay_horizon_seconds": manifest["duration_seconds"],
        "synthran_mqtt_service_id": service_id,
        "synthran_mqtt_service_intent_file": str(service_intent_path.resolve()),
    }
    if cellular_reader_resolution is not None:
        variables["synthran_cellular_reader_resolution_file"] = str(
            cellular_reader_resolution.resolve()
        )
    (run / "experiment-vars.yml").write_text(yaml.safe_dump(variables, sort_keys=False))


def _run_playbook(
    run: Path,
    playbook: Path,
    *,
    private: Path | None = None,
    extra_vars_file: Path | None = None,
) -> None:
    if private is None:
        private = _active_private_dir(
            expected_deployment_hash=_expected_attachment_hash(run)
        )
    else:
        private = private.resolve()
        os.environ["SYNTHRAN_PRIVATE_DIR"] = str(private)

    environment = dict(os.environ)
    environment["ANSIBLE_CONFIG"] = str(private / "ansible/ansible.cfg")
    environment["ANSIBLE_ROLES_PATH"] = os.pathsep.join(
        [
            str(SERVICE_ANSIBLE / "roles"),
            str(EXPERIMENT_ANSIBLE / "roles"),
            str(private / "ansible/roles"),
        ]
    )
    environment["SYNTHRAN_PRIVATE_DIR"] = str(private)
    secrets_file = private / "experiment-secrets.yml"
    if not secrets_file.is_file():
        raise FileNotFoundError("private MQTT credentials are missing; prepare the experiment first")
    executable = Path(sys.executable).with_name("ansible-playbook")
    command = [
        str(executable),
        "-i",
        str(private / "inventory.yml"),
        "-e",
        "@" + str(private / "ansible/group_vars/all/all.yml"),
        "-e",
        "@" + str(private / "deployment-vars.yml"),
        "-e",
        "@" + str(run / "experiment-vars.yml"),
        "-e",
        "@" + str(secrets_file),
    ]
    if extra_vars_file is not None:
        command.extend(["-e", "@" + str(extra_vars_file)])
    command.append(str(playbook))
    subprocess.run(command, cwd=ROOT, env=environment, check=True)


def _refresh_experiment_eligibility(run: Path) -> dict:
    expected_hash = _expected_attachment_hash(run)
    attachment = _attachment({"deployment_hash": expected_hash})
    private = Path(attachment["private_execution_dir"]).resolve()
    evidence = run / "experiment-eligibility-evidence.json"
    cluster = run / "experiment-eligibility-cluster.json"
    variables = {
        "run_dir": str(run),
        "synthran_live_evidence_file": str(evidence.resolve()),
        "synthran_live_cluster_file": str(cluster.resolve()),
    }
    vars_file = run / "experiment-eligibility-vars.yml"
    vars_file.write_text(yaml.safe_dump(variables, sort_keys=False), encoding="utf-8")
    _run_playbook(
        run,
        private / "ansible/playbooks/verify_live_testbed.yml",
        private=private,
        extra_vars_file=vars_file,
    )
    eligible = prove_experiment_eligible(
        evidence,
        {"deployment_hash": expected_hash},
        attachment=attachment,
        cluster_snapshot_path=cluster,
        max_age_seconds=120,
    )
    snapshot = {
        key: value
        for key, value in eligible.items()
        if key != "private_execution_dir"
    }
    (run / "experiment-eligible.json").write_text(
        json.dumps(snapshot, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return eligible


def run_workload(run: Path) -> None:
    eligible = _refresh_experiment_eligibility(run)
    _validate_resolved_cellular_readers(run, eligible)
    reader_executions = _write_live_reader_executions(run, eligible)
    if reader_executions is not None:
        _update_experiment_vars(
            run,
            {
                "synthran_reader_executions_file": str(
                    reader_executions.resolve()
                )
            },
        )
    _run_playbook(
        run,
        EXPERIMENT_ANSIBLE / "playbooks/mqtt.yml",
        private=Path(eligible["private_execution_dir"]),
    )
    _seal_mqtt_service(run)


def cleanup(run: Path) -> None:
    _run_playbook(run, EXPERIMENT_ANSIBLE / "playbooks/cleanup.yml")


def finalize(run: Path) -> None:
    from synthran.results import reconcile

    publishers = run / "publisher.jsonl"
    sources = [
        source
        for source in sorted(run.glob("publisher-*.jsonl"))
        if source != publishers
    ]
    partial = run / "partial-software-publishers.jsonl"
    if partial.is_file():
        sources.append(partial)

    seen: set[str] = set()
    with publishers.open("w") as stream:
        for source in sources:
            for line in source.read_text().splitlines():
                if not line.strip() or line in seen:
                    continue
                seen.add(line)
                stream.write(line + "\n")
    summary = reconcile(
        run / "model/events.jsonl",
        publishers,
        run / "broker.jsonl",
        run / "summary.json",
        run / "experiment-scenario.yml",
        True,
    )
    print(json.dumps(summary, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "phase", choices=("configure", "prepare", "run", "cleanup", "finalize")
    )
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--prepared-workload", type=Path)
    parser.add_argument("--resume-from", type=Path)
    parser.add_argument("--source-config", type=Path)
    args = parser.parse_args()
    if args.phase == "configure":
        if not args.source_config:
            parser.error("configure requires --source-config")
        configure(args.config, args.source_config)
    else:
        if not args.run_dir:
            parser.error(f"{args.phase} requires --run-dir")
        run = args.run_dir.resolve()
        if args.phase == "prepare":
            prepare(args.config, run, args.prepared_workload, args.resume_from)
        elif args.phase == "run":
            run_workload(run)
        elif args.phase == "cleanup":
            cleanup(run)
        else:
            finalize(run)


if __name__ == "__main__":
    main()
