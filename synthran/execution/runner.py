"""Run a composed reader workload against an already accepted testbed.

No reservation, deployment repair, campaign, calibration or study control lives
here. Each invocation owns one new evidence directory and one MQTT service.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import uuid

import yaml

from synthran.ambient_iot.scenario import load_scenario
from synthran.composition.readers import cellular_reader_intent
from synthran.execution.authority import require_fresh, check_hash
from synthran.execution.composition import write_resolved_readers
from synthran.execution.evidence import attest_delivery
from synthran.execution.path import build_reader_path_plan, prepare_path_plan_files
from synthran.execution.readers import resolve_live_reader_executions
from synthran.mqtt_auth import write_credentials
from synthran.services.mqtt import build_mqtt_service_intent
from synthran.testbed_attachment import attach_active_deployment, prove_service_ready, requirements_from_deployment
from synthran.workload.bundle import validate_bundle, read_events

ROOT = Path(__file__).resolve().parents[2]
ANSIBLE = Path(__file__).parent / "ansible"


def read_json(path):
    return json.loads(Path(path).read_text())


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text().splitlines() if line.strip()]


def write_json(path, value):
    Path(path).write_text(json.dumps(value, indent=2, sort_keys=True) + "\n")


def playbook(name, run, private, variables, *, inventory=None):
    variables_file = run / "service-vars.yml"
    variables_file.write_text(yaml.safe_dump(variables, sort_keys=False))
    environment = dict(os.environ)
    environment.update(ANSIBLE_CONFIG=str(private / "ansible/ansible.cfg"),
                       ANSIBLE_ROLES_PATH=os.pathsep.join((str(ANSIBLE / "roles"),
                           str(ROOT / "synthran/services/ansible/roles"), str(private / "ansible/roles"))),
                       SYNTHRAN_PRIVATE_DIR=str(private))
    executable = shutil.which("ansible-playbook")
    if not executable:
        raise RuntimeError("ansible-playbook is required; install the deployment extra")
    command = [executable, "-i", str(inventory or private / "inventory.yml")]
    for source in (private / "ansible/group_vars/all/all.yml", private / "deployment-vars.yml",
                   variables_file, private / "reader-services" / variables["synthran_operation_id"] / "mqtt-secrets.yml"):
        command += ["-e", "@" + str(source)]
    path = Path(name) if Path(name).is_absolute() else ANSIBLE / "playbooks" / name
    subprocess.run([*command, str(path)], env=environment, cwd=ROOT, check=True)


def publisher_inventory(private, run, plan, deployment, *, paths=None):
    inventory = yaml.safe_load((private / "inventory.yml").read_text())
    hosts = {}
    for path in plan["paths"] if paths is None else paths:
        location = path["source"]["execution"]
        host = location["host"] if location["kind"] == "physical_host" else deployment["nodes"]["ran"]
        hosts.setdefault(host, {"synthran_reader_paths": []})["synthran_reader_paths"].append(path)
    inventory.setdefault("all", {}).setdefault("children", {})["reader_hosts"] = {"hosts": hosts}
    destination = run / "reader-inventory.yml"
    destination.write_text(yaml.safe_dump(inventory, sort_keys=False))
    destination.chmod(0o600)
    return destination


def refresh(run, private, variables, attachment):
    evidence = run / "service-readiness-evidence.json"
    cluster = run / "service-readiness-cluster.json"
    playbook(private / "ansible/playbooks/verify_live_testbed.yml", run, private,
             {**variables, "synthran_live_evidence_file": str(evidence),
              "synthran_live_cluster_file": str(cluster)})
    ready = prove_service_ready(evidence, {"deployment_hash": attachment["deployment_hash"]},
                                attachment=attachment, cluster_snapshot_path=cluster)
    write_json(run / "service-ready.json", {k: v for k, v in ready.items() if k != "private_execution_dir"})
    return read_json(evidence)


def _publisher_session(run, key, path_id):
    rows = read_jsonl(run / f"publisher-{key}.jsonl")
    sessions = [
        row for row in rows
        if row.get("record_type") == "session" and row.get("path_id") == path_id
    ]
    if len(sessions) != 1:
        raise ValueError("publisher evidence must contain exactly one selected path session")
    return sessions[0]


def collect_translation(run, private, variables, attachment, path, key):
    """Retain exact UPF conntrack translation evidence for declared NAT cores."""

    core = str(attachment["deployment"].get("core", "")).lower()
    if core not in {"open5gs", "free5gc"}:
        return None
    session = _publisher_session(run, key, path["path_id"])
    source = session.get("socket_source")
    peer = session.get("socket_peer")
    if (not isinstance(source, list) or len(source) != 2
            or not isinstance(peer, list) or len(peer) != 2):
        raise ValueError("publisher session has no concrete socket tuple for NAT attestation")
    translation_variables = {
        **variables,
        "synthran_translation_core": core,
        "synthran_translation_namespace": attachment["deployment"]["topology"]["namespace"],
        "synthran_translation_path_id": path["path_id"],
        "synthran_translation_key": key,
        "synthran_translation_source_address": source[0],
        "synthran_translation_source_port": int(source[1]),
        "synthran_translation_destination_address": peer[0],
        "synthran_translation_destination_port": int(peer[1]),
    }
    playbook("translation.yml", run, private, translation_variables)
    destination = run / f"translation-{key}.json"
    if not destination.is_file():
        raise ValueError("UPF translation attestation produced no evidence")
    return destination


def publish_paths(run, private, variables, attachment, composition, plan):
    """Prepare each runtime, then re-prove its binding immediately before use."""
    service = read_json(run / "mqtt-service.json")
    for path in plan["paths"]:
        inventory = publisher_inventory(private, run, plan, attachment["deployment"], paths=[path])
        playbook("prepare.yml", run, private, variables, inventory=inventory)
        live = refresh(run, private, variables, attachment)
        executions = resolve_live_reader_executions(composition, live)
        require_fresh(executions["live_evidence_observed_at"])
        current = build_reader_path_plan(executions, service)
        if path not in current["paths"]:
            raise ValueError("reader UE/session binding changed while preparing its runtime")
        key = hashlib.sha256(path["path_id"].encode()).hexdigest()
        write_json(run / f"execution-before-{key}.json", executions)
        playbook("publish.yml", run, private,
                 {**variables, "synthran_binding_observed_at": executions["live_evidence_observed_at"]},
                 inventory=inventory)
        collect_translation(run, private, variables, attachment, path, key)
        live = refresh(run, private, variables, attachment)
        executions = resolve_live_reader_executions(composition, live)
        require_fresh(executions["live_evidence_observed_at"])
        if path not in build_reader_path_plan(executions, service)["paths"]:
            raise ValueError("reader UE/session binding changed during publication")
        write_json(run / f"execution-after-{key}.json", executions)


def _execute(config, output):
    from synthran.workload.trace import generate

    scenario = load_scenario(config)
    if cellular_reader_intent(scenario) is None:
        raise ValueError("reader service execution requires explicit composition.cellular_readers")
    attachment = attach_active_deployment(requirements_from_deployment(scenario["deployment"]))
    private = Path(attachment["private_execution_dir"])
    run = Path(output).resolve()
    # Fresh operation directories prevent stale receipts and partial results being reused.
    run.mkdir(parents=True, exist_ok=False, mode=0o700)
    operation = uuid.uuid4().hex[:16]
    claim = ROOT / ".synthran/reader-service-claim.json"
    with (private / "reader-service.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if claim.exists():
            raise ValueError("a prior reader service requires cleanup/recovery: " + str(claim))
        write_json(claim, {"operation_id": operation, "output": str(run)})
        variables = {"run_dir": str(run), "synthran_operation_id": operation,
                     "synthran_source_root": str(ROOT), "synthran_mqtt_service_id": "mqtt-" + operation,
                     "mqtt_qos": scenario["mqtt"].get("qos", 1),
                     "mqtt_drain_seconds": scenario["mqtt"].get("drain_seconds", 60)}
        service_started = False
        plan = None
        cleanup_ok = False
        try:
            write_credentials(private / "reader-services" / operation)
            write_json(run / "accepted-testbed.json", {k: v for k, v in attachment.items() if k != "private_execution_dir"})
            generate(config, run / "model")
            manifest = validate_bundle(run / "model")
            variables["synthran_replay_horizon_seconds"] = manifest["duration_seconds"]
            resolution = write_resolved_readers(run, scenario, attachment)
            composition = read_json(resolution)
            live = refresh(run, private, variables, attachment)
            executions = resolve_live_reader_executions(composition, live)
            write_json(run / "resolved-reader-executions.json", executions)
            intent = build_mqtt_service_intent(scenario["mqtt"], attachment["deployment"],
                       service_id=variables["synthran_mqtt_service_id"],
                       deployment_hash=attachment["deployment_hash"], workload_schema_version=2,
                       composition_hash=composition["composition_hash"])
            write_json(run / "mqtt-service-intent.json", intent)
            variables["synthran_mqtt_service_intent_file"] = str(run / "mqtt-service-intent.json")
            # Staging contains only generic publisher/collector dependencies.
            for relative in ("__init__.py", "cli.py", "workload/__init__.py", "workload/replay.py",
                             "workload/bundle.py", "workload/cleanup.py"):
                destination = run / "runtime/synthran" / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / "synthran" / relative, destination)
            service_started = True
            playbook("service.yml", run, private, variables)
            # Service installation may take minutes. Re-prove UE placement afterwards.
            live = refresh(run, private, variables, attachment)
            executions = resolve_live_reader_executions(composition, live)
            write_json(run / "resolved-reader-executions.json", executions)
            require_fresh(executions["live_evidence_observed_at"])
            plan = prepare_path_plan_files(executions_path=run / "resolved-reader-executions.json",
                        service_intent_path=run / "mqtt-service-intent.json",
                        service_observation_path=run / "mqtt-service-observation.json",
                        service_output_path=run / "mqtt-service.json", plan_output_path=run / "reader-path-plan.json")
            publish_paths(run, private, variables, attachment, composition, plan)
            playbook("collect.yml", run, private, variables)
            publishers, routes, translations = [], {}, {}
            for path in plan["paths"]:
                key = hashlib.sha256(path["path_id"].encode()).hexdigest()
                publishers += read_jsonl(run / f"publisher-{key}.jsonl")
                routes[path["path_id"]] = {**read_json(run / f"route-{key}.json"),
                                           "post_publish": read_json(run / f"route-after-{key}.json")}
                translation = run / f"translation-{key}.json"
                if translation.is_file():
                    translations[path["path_id"]] = read_json(translation)
            report = attest_delivery(plan, read_events(run / "model/events.jsonl"), publishers,
                                     read_jsonl(run / "broker.jsonl"), (run / "mqtt-connections.log").read_text(),
                                     routes, translations)
            write_json(run / "delivery-evidence.json", report)
            cleanup_ok = True
        except BaseException as exc:
            write_json(run / "failure.json", {"status": "failed", "error": str(exc)})
            raise
        finally:
            # Recover partially prepared runtimes as well as started publishers.
            # Reconstruct context from the retained plan, never transient Ansible facts.
            if plan is not None:
                try:
                    inventory = publisher_inventory(private, run, plan, attachment["deployment"])
                    playbook("recover.yml", run, private, variables, inventory=inventory)
                except BaseException as exc:
                    cleanup_ok = False
                    write_json(run / "reader-cleanup-failure.json", {"status": "recovery-required", "error": str(exc)})
            if service_started:
                try:
                    playbook("cleanup.yml", run, private, variables)
                except BaseException as exc:
                    cleanup_ok = False
                    write_json(run / "cleanup-failure.json", {"status": "recovery-required", "error": str(exc)})
            else:
                cleanup_ok = True  # No remote resources acquired.
            if cleanup_ok:
                claim.unlink()
                (private / "reader-services" / operation / "mqtt-secrets.yml").unlink(missing_ok=True)
            write_json(run / "operation.json", {"operation_id": operation,
                       "status": ("failed" if (run / "failure.json").exists() else "complete")
                       if cleanup_ok else "recovery-required"})
        if not cleanup_ok:
            raise RuntimeError("reader service cleanup failed; recovery required")
    return run / "delivery-evidence.json"


def _recover(output):
    run = Path(output).resolve()
    snapshot = read_json(run / "accepted-testbed.json")
    attachment = attach_active_deployment({"deployment_hash": snapshot["deployment_hash"]})
    private = Path(attachment["private_execution_dir"])
    with (private / "reader-service.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        claim = ROOT / ".synthran/reader-service-claim.json"
        owner = read_json(claim)
        if owner.get("output") != str(run):
            raise ValueError("recovery output does not own the retained deployment claim")
        variables = yaml.safe_load((run / "service-vars.yml").read_text())
        if variables.get("synthran_operation_id") != owner.get("operation_id"):
            raise ValueError("recovery variables differ from the retained operation")
        plan_file = run / "reader-path-plan.json"
        if plan_file.exists():
            plan = read_json(plan_file)
            check_hash(plan, "path_plan_hash")
            if plan["deployment_hash"] != attachment["deployment_hash"]:
                raise ValueError("recovery plan belongs to another deployment")
            inventory = publisher_inventory(private, run, plan, attachment["deployment"])
            playbook("recover.yml", run, private, variables, inventory=inventory)
        playbook("cleanup.yml", run, private, variables)
        claim.unlink()
        (private / "reader-services" / owner["operation_id"] / "mqtt-secrets.yml").unlink(missing_ok=True)
        write_json(run / "recovery.json", {"operation_id": owner["operation_id"], "status": "cleaned"})
    return run / "recovery.json"


@contextmanager
def deployment_lock():
    directory = ROOT / ".synthran"
    directory.mkdir(exist_ok=True)
    with (directory / "deploy.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def execute(config, output):
    with deployment_lock():
        return _execute(config, output)


def recover(output):
    with deployment_lock():
        return _recover(output)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m synthran.execution.runner")
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    print(execute(args.config, args.output))


if __name__ == "__main__":
    main()
