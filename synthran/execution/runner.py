"""Run a composed reader workload against an already accepted testbed.

No reservation, deployment repair, campaign, calibration or study control lives
here. Each invocation owns one new evidence directory and one MQTT service.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import uuid

import yaml

from synthran.ambient_iot.scenario import load_scenario
from synthran.composition.readers import cellular_reader_intent
from synthran.execution.authority import require_fresh, check_hash
from synthran.execution.composition import write_resolved_readers
from synthran.execution.evidence import attest_delivery
from synthran.execution.path import build_reader_path_plan, prepare_path_plan_files
from synthran.execution.readers import resolve_live_reader_executions
from synthran.services.mqtt_auth import write_credentials
from synthran.services.mqtt import build_mqtt_service_intent
from synthran.testbed.attachment import (
    attach_active_deployment,
    prove_service_ready,
    requirements_from_deployment,
)
from synthran.workload.bundle import validate_bundle, read_events
from synthran.core.jsonio import write_json_atomic
from synthran.core.locks import acquire_exclusive
from synthran.core.paths import PACKAGE_ROOT, SOURCE_ROOT
from synthran.core.errors import annotate, failure_detail
from synthran.core.process import record_failure
from synthran.core.errors import run_command

ROOT = SOURCE_ROOT
ANSIBLE = Path(__file__).parent / "ansible"
# Package files copied to reader and MQTT hosts for `synthran.cli workload
# replay|collect`. They carry only generic publisher/collector dependencies.
STAGED_RUNTIME = (
    "__init__.py",
    "cli.py",
    "core/__init__.py",
    "core/errors.py",
    "core/process.py",
    "workload/__init__.py",
    "workload/replay.py",
    "workload/bundle.py",
)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path):
    return [
        json.loads(line)
        for line in Path(path).read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def write_json(path, value):
    write_json_atomic(Path(path), value, parents=False)


def stage_runtime(destination):
    """Copy the staged publisher/collector package below ``destination``."""
    copied = []
    for relative in STAGED_RUNTIME:
        target = Path(destination) / "synthran" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(PACKAGE_ROOT / relative, target)
        copied.append(target)
    return copied


def playbook(name, run, private, variables, *, inventory=None):
    variables_file = run / "service-vars.yml"
    variables_file.write_text(
        yaml.safe_dump(variables, sort_keys=False), encoding="utf-8"
    )
    environment = dict(os.environ)
    environment.update(
        ANSIBLE_CONFIG=str(private / "ansible/ansible.cfg"),
        ANSIBLE_ROLES_PATH=os.pathsep.join(
            (
                str(ANSIBLE / "roles"),
                str(PACKAGE_ROOT / "services/ansible/roles"),
                str(private / "ansible/roles"),
            )
        ),
        SYNTHRAN_PRIVATE_DIR=str(private),
    )
    executable = shutil.which("ansible-playbook")
    if not executable:
        raise RuntimeError("ansible-playbook is required; install the deployment extra")
    command = [executable, "-i", str(inventory or private / "inventory.yml")]
    for source in (
        private / "ansible/group_vars/all/all.yml",
        private / "deployment-vars.yml",
        variables_file,
        private
        / "reader-services"
        / variables["synthran_operation_id"]
        / "mqtt-secrets.yml",
    ):
        command += ["-e", "@" + str(source)]
    path = Path(name) if Path(name).is_absolute() else ANSIBLE / "playbooks" / name
    subprocess.run([*command, str(path)], env=environment, cwd=ROOT, check=True)


def publisher_inventory(private, run, plan, deployment, *, paths=None):
    inventory = yaml.safe_load((private / "inventory.yml").read_text(encoding="utf-8"))
    hosts = {}
    for path in plan["paths"] if paths is None else paths:
        location = path["source"]["execution"]
        host = (
            location["host"]
            if location["kind"] == "physical_host"
            else deployment["nodes"]["ran"]
        )
        hosts.setdefault(host, {"synthran_reader_paths": []})[
            "synthran_reader_paths"
        ].append(path)
    inventory.setdefault("all", {}).setdefault("children", {})["reader_hosts"] = {
        "hosts": hosts
    }
    destination = run / "reader-inventory.yml"
    destination.write_text(yaml.safe_dump(inventory, sort_keys=False), encoding="utf-8")
    destination.chmod(0o600)
    return destination


def refresh(run, private, variables, attachment):
    evidence = run / "service-readiness-evidence.json"
    cluster = run / "service-readiness-cluster.json"
    playbook(
        private / "ansible/playbooks/verify_live_testbed.yml",
        run,
        private,
        {
            **variables,
            "synthran_live_evidence_file": str(evidence),
            "synthran_live_cluster_file": str(cluster),
        },
    )
    ready = prove_service_ready(
        evidence,
        {"deployment_hash": attachment["deployment_hash"]},
        attachment=attachment,
        cluster_snapshot_path=cluster,
    )
    write_json(
        run / "service-ready.json",
        {k: v for k, v in ready.items() if k != "private_execution_dir"},
    )
    return read_json(evidence)


def _bound_path_operation(
    run,
    private,
    variables,
    attachment,
    composition,
    service,
    path,
    inventory,
    operation,
    *,
    changed_before,
    changed_during,
):
    """Prepare one path's runtime and run ``operation`` while its binding holds.

    The live UE/session binding is refreshed and proven fresh after
    preparation and again after the operation; the path must still be
    selected each time. The executions seen before and after are retained.
    Returns the path key used for the retained files.
    """
    playbook("prepare.yml", run, private, variables, inventory=inventory)
    live = refresh(run, private, variables, attachment)
    executions = resolve_live_reader_executions(composition, live)
    require_fresh(executions["live_evidence_observed_at"])
    if path not in build_reader_path_plan(executions, service)["paths"]:
        raise ValueError(changed_before)
    key = hashlib.sha256(path["path_id"].encode()).hexdigest()
    write_json(run / f"execution-before-{key}.json", executions)
    playbook(
        operation,
        run,
        private,
        {
            **variables,
            "synthran_binding_observed_at": executions["live_evidence_observed_at"],
        },
        inventory=inventory,
    )
    live = refresh(run, private, variables, attachment)
    executions = resolve_live_reader_executions(composition, live)
    require_fresh(executions["live_evidence_observed_at"])
    if path not in build_reader_path_plan(executions, service)["paths"]:
        raise ValueError(changed_during)
    write_json(run / f"execution-after-{key}.json", executions)
    return key


def publish_paths(run, private, variables, attachment, composition, plan):
    """Prepare each runtime, then re-prove its binding immediately before use."""
    service = read_json(run / "mqtt-service.json")
    variables = {
        **variables,
        "synthran_translation_context": translation_context(
            attachment, plan, variables
        ),
    }
    for path in plan["paths"]:
        inventory = publisher_inventory(
            private, run, plan, attachment["deployment"], paths=[path]
        )
        _bound_path_operation(
            run,
            private,
            variables,
            attachment,
            composition,
            service,
            path,
            inventory,
            "publish.yml",
            changed_before=(
                "reader UE/session binding changed while preparing its runtime"
            ),
            changed_during="reader UE/session binding changed during publication",
        )


def qualify_wrong_route_paths(run, private, variables, attachment, composition, plan):
    """Exercise the live production route guard without publishing application traffic."""
    if len(plan["paths"]) != 1:
        raise ValueError(
            "wrong-route qualification requires exactly one resolved reader path"
        )
    path = plan["paths"][0]
    if path["source"]["execution"].get("kind") != "software_namespace":
        raise ValueError(
            "wrong-route qualification currently requires one software UE path"
        )

    service = read_json(run / "mqtt-service.json")
    inventory = publisher_inventory(
        private, run, plan, attachment["deployment"], paths=[path]
    )
    key = _bound_path_operation(
        run,
        private,
        variables,
        attachment,
        composition,
        service,
        path,
        inventory,
        "qualify_wrong_route.yml",
        changed_before=(
            "reader UE/session binding changed before wrong-route qualification"
        ),
        changed_during=(
            "reader UE/session binding changed during wrong-route qualification"
        ),
    )

    evidence = read_json(run / f"wrong-route-{key}.json")
    if (
        evidence.get("status") != "rejected-as-expected"
        or evidence.get("path_id") != path["path_id"]
    ):
        raise ValueError("wrong-route qualification evidence is incomplete")
    return {
        "schema_version": 1,
        "status": "passed",
        "operation_id": variables["synthran_operation_id"],
        "deployment_hash": plan["deployment_hash"],
        "path_plan_hash": plan["path_plan_hash"],
        "paths": [evidence],
        "claim_boundary": (
            "Live wrong-route guard rejection only; no successful delivery, RF or latency claim."
        ),
    }


def translation_context(attachment, plan, variables):
    """Bind translation evidence to the namespace sealed by deployment identity."""

    identity_file = attachment.get("identity_file")
    if not isinstance(identity_file, str) or not identity_file:
        raise ValueError("accepted deployment attachment has no identity file")
    identity = read_json(identity_file)
    deployment = identity.get("deployment")
    topology = deployment.get("topology") if isinstance(deployment, dict) else None
    namespace = str(topology.get("namespace", "")) if isinstance(topology, dict) else ""
    if not namespace:
        raise ValueError(
            "accepted deployment identity has no selected Kubernetes namespace"
        )

    core = str(variables.get("synthran_translation_core", "")).lower()
    if not core or str(deployment.get("core", "")).lower() != core:
        raise ValueError("translation core differs from accepted deployment identity")

    return {
        "operation_id": variables.get("synthran_operation_id"),
        "deployment_hash": plan["deployment_hash"],
        "path_plan_hash": plan["path_plan_hash"],
        "configuration_hash": attachment.get("configuration_hash"),
        "core": core,
        "namespace": namespace,
    }


def _execute(config, output, *, qualification=None):
    from synthran.workload.trace import generate

    if qualification not in (None, "wrong-route"):
        raise ValueError("unsupported reader qualification mode")
    scenario = load_scenario(config)
    if cellular_reader_intent(scenario) is None:
        raise ValueError(
            "reader service execution requires explicit composition.cellular_readers"
        )
    attachment = attach_active_deployment(
        requirements_from_deployment(scenario["deployment"])
    )
    private = Path(attachment["private_execution_dir"])
    run = Path(output).resolve()
    # Fresh operation directories prevent stale receipts and partial results being reused.
    run.mkdir(parents=True, exist_ok=False, mode=0o700)
    operation = uuid.uuid4().hex[:16]
    claim = ROOT / ".synthran/reader-service-claim.json"
    with (private / "reader-service.lock").open("a", encoding="utf-8") as lock:
        acquire_exclusive(lock)
        if claim.exists():
            raise ValueError(
                "a prior reader service requires cleanup/recovery: " + str(claim)
            )
        write_json(claim, {"operation_id": operation, "output": str(run)})
        variables = {
            "run_dir": str(run),
            "synthran_operation_id": operation,
            "synthran_source_root": str(ROOT),
            "synthran_mqtt_service_id": "mqtt-" + operation,
            "synthran_translation_core": str(
                attachment["deployment"].get("core", "")
            ).lower(),
            "mqtt_qos": scenario["mqtt"].get("qos", 1),
            "mqtt_drain_seconds": scenario["mqtt"].get("drain_seconds", 60),
        }
        service_started = False
        plan = None
        cleanup_ok = False
        failed = False
        stage = "preparation"
        try:
            write_credentials(private / "reader-services" / operation)
            write_json(
                run / "accepted-testbed.json",
                {k: v for k, v in attachment.items() if k != "private_execution_dir"},
            )
            # The frozen model runs here; its exceptions keep their own types.
            stage = "model"
            generate(config, run / "model")
            manifest = validate_bundle(run / "model")
            variables["synthran_replay_horizon_seconds"] = manifest["duration_seconds"]
            stage = "composition"
            resolution = write_resolved_readers(run, scenario, attachment)
            composition = read_json(resolution)
            live = refresh(run, private, variables, attachment)
            executions = resolve_live_reader_executions(composition, live)
            write_json(run / "resolved-reader-executions.json", executions)
            intent = build_mqtt_service_intent(
                scenario["mqtt"],
                attachment["deployment"],
                service_id=variables["synthran_mqtt_service_id"],
                deployment_hash=attachment["deployment_hash"],
                workload_schema_version=2,
                composition_hash=composition["composition_hash"],
            )
            write_json(run / "mqtt-service-intent.json", intent)
            variables["synthran_mqtt_service_intent_file"] = str(
                run / "mqtt-service-intent.json"
            )
            stage = "service"
            stage_runtime(run / "runtime")
            service_started = True
            playbook("service.yml", run, private, variables)
            # Service installation may take minutes. Re-prove UE placement afterwards.
            live = refresh(run, private, variables, attachment)
            executions = resolve_live_reader_executions(composition, live)
            write_json(run / "resolved-reader-executions.json", executions)
            require_fresh(executions["live_evidence_observed_at"])
            stage = "path-plan"
            plan = prepare_path_plan_files(
                executions_path=run / "resolved-reader-executions.json",
                service_intent_path=run / "mqtt-service-intent.json",
                service_observation_path=run / "mqtt-service-observation.json",
                service_output_path=run / "mqtt-service.json",
                plan_output_path=run / "reader-path-plan.json",
            )
            if qualification == "wrong-route":
                stage = "wrong-route"
                report = qualify_wrong_route_paths(
                    run, private, variables, attachment, composition, plan
                )
                write_json(run / "wrong-route-qualification.json", report)
            else:
                stage = "publish"
                publish_paths(run, private, variables, attachment, composition, plan)
                stage = "collect"
                playbook("collect.yml", run, private, variables)
                publishers, routes, translations, authorities = [], {}, {}, {}
                for path in plan["paths"]:
                    key = hashlib.sha256(path["path_id"].encode()).hexdigest()
                    publishers += read_jsonl(run / f"publisher-{key}.jsonl")
                    routes[path["path_id"]] = {
                        **read_json(run / f"route-{key}.json"),
                        "post_publish": read_json(run / f"route-after-{key}.json"),
                    }
                    translation = run / f"translation-{key}.json"
                    if translation.is_file():
                        translations[path["path_id"]] = read_json(translation)
                        authorities[path["path_id"]] = read_json(
                            run / f"translation-authority-{key}.json"
                        )
                stage = "attestation"
                report = attest_delivery(
                    plan,
                    read_events(run / "model/events.jsonl"),
                    publishers,
                    read_jsonl(run / "broker.jsonl"),
                    (run / "mqtt-connections.log").read_text(encoding="utf-8"),
                    routes,
                    translations,
                    translation_authorities=authorities,
                    translation_context=translation_context(
                        attachment, plan, variables
                    ),
                )
                write_json(run / "delivery-evidence.json", report)
            cleanup_ok = True
        except BaseException as exc:
            failed = True
            record_failure(
                exc,
                write_json,
                run / "failure.json",
                {
                    "status": "failed",
                    "error": str(exc),
                    "detail": failure_detail(annotate(exc, stage=stage)),
                },
            )
            raise
        finally:
            # Recover partially prepared runtimes as well as started publishers.
            # Reconstruct context from the retained plan, never transient Ansible facts.
            if plan is not None:
                try:
                    inventory = publisher_inventory(
                        private, run, plan, attachment["deployment"]
                    )
                    playbook(
                        "recover.yml", run, private, variables, inventory=inventory
                    )
                except BaseException as exc:
                    cleanup_ok = False
                    record_failure(
                        exc,
                        write_json,
                        run / "reader-cleanup-failure.json",
                        {
                            "status": "recovery-required",
                            "error": str(exc),
                            "detail": failure_detail(
                                annotate(exc, stage="reader-recovery")
                            ),
                        },
                    )
            if service_started:
                try:
                    playbook("cleanup.yml", run, private, variables)
                except BaseException as exc:
                    cleanup_ok = False
                    record_failure(
                        exc,
                        write_json,
                        run / "cleanup-failure.json",
                        {
                            "status": "recovery-required",
                            "error": str(exc),
                            "detail": failure_detail(
                                annotate(exc, stage="service-cleanup")
                            ),
                        },
                    )
            else:
                cleanup_ok = True  # No remote resources acquired.
            if cleanup_ok:
                claim.unlink()
                (private / "reader-services" / operation / "mqtt-secrets.yml").unlink(
                    missing_ok=True
                )
            outcome = {
                "operation_id": operation,
                "status": ("failed" if failed else "complete")
                if cleanup_ok
                else "recovery-required",
            }
            if failed:
                outcome["failed_stage"] = stage
            write_json(run / "operation.json", outcome)
        if not cleanup_ok:
            raise RuntimeError("reader service cleanup failed; recovery required")
    return run / (
        "wrong-route-qualification.json"
        if qualification == "wrong-route"
        else "delivery-evidence.json"
    )


def _recover(output):
    run = Path(output).resolve()
    snapshot = read_json(run / "accepted-testbed.json")
    attachment = attach_active_deployment(
        {"deployment_hash": snapshot["deployment_hash"]}
    )
    private = Path(attachment["private_execution_dir"])
    with (private / "reader-service.lock").open("a", encoding="utf-8") as lock:
        acquire_exclusive(lock)
        claim = ROOT / ".synthran/reader-service-claim.json"
        owner = read_json(claim)
        if owner.get("output") != str(run):
            raise ValueError(
                "recovery output does not own the retained deployment claim"
            )
        variables = yaml.safe_load(
            (run / "service-vars.yml").read_text(encoding="utf-8")
        )
        if variables.get("synthran_operation_id") != owner.get("operation_id"):
            raise ValueError("recovery variables differ from the retained operation")
        plan_file = run / "reader-path-plan.json"
        if plan_file.exists():
            plan = read_json(plan_file)
            check_hash(plan, "path_plan_hash")
            if plan["deployment_hash"] != attachment["deployment_hash"]:
                raise ValueError("recovery plan belongs to another deployment")
            inventory = publisher_inventory(
                private, run, plan, attachment["deployment"]
            )
            playbook("recover.yml", run, private, variables, inventory=inventory)
        playbook("cleanup.yml", run, private, variables)
        claim.unlink()
        (
            private / "reader-services" / owner["operation_id"] / "mqtt-secrets.yml"
        ).unlink(missing_ok=True)
        write_json(
            run / "recovery.json",
            {"operation_id": owner["operation_id"], "status": "cleaned"},
        )
    return run / "recovery.json"


@contextmanager
def deployment_lock():
    directory = ROOT / ".synthran"
    directory.mkdir(exist_ok=True)
    with (directory / "deploy.lock").open("a", encoding="utf-8") as lock:
        acquire_exclusive(lock)
        yield


def execute(config, output):
    with deployment_lock():
        return _execute(config, output)


def qualify_wrong_route(config, output):
    with deployment_lock():
        return _execute(config, output, qualification="wrong-route")


def recover(output):
    with deployment_lock():
        return _recover(output)


def _main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m synthran.execution.runner")
    parser.add_argument("--config", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args(argv)
    print(execute(args.config, args.output))


def main(argv=None):
    """Run the command; an expected failure is reported in one line."""
    return run_command(lambda: _main(argv), program="synthran reader run")


if __name__ == "__main__":
    main()
