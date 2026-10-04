"""Path resolution follows docs/architecture/paths.md, whatever the working directory."""

from __future__ import annotations

import ast
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

from synthran.testbed import candidates
from synthran.core import paths
from synthran.qualification import controller as controller_qualification
from synthran.qualification.evidence import software as software_evidence
from synthran.qualification.policy import software as software_policy
from synthran.testbed import inventory, scenario
from synthran.testbed.reservation import pos
from tests.fixtures.source_analysis import ROOT, module_files, non_frozen_modules, parse

RECORD = ROOT / "docs/architecture/paths.md"


def _supported_fixture() -> dict:
    policy = controller_qualification.load_policy()
    row = next(
        row
        for row in candidates.load_matrix()["rows"]
        if row["state"] != "unsupported" and row["platform"] == "rfsim"
    )
    return controller_qualification.fixture_for_row(row, policy)


def test_production_code_never_changes_the_working_directory():
    for name in non_frozen_modules():
        tree = parse(module_files()[name])
        with_chdir = [
            node
            for node in ast.walk(tree)
            if (isinstance(node, ast.Name) and node.id == "chdir")
            or (isinstance(node, ast.Attribute) and node.attr == "chdir")
            or (
                isinstance(node, ast.alias)
                and node.name in {"chdir", "os.chdir", "contextlib.chdir"}
            )
        ]
        assert not with_chdir, name


def test_checkout_root_prefers_the_package_checkout(tmp_path, monkeypatch):
    package_checkout, working = tmp_path / "package", tmp_path / "working"
    for root in (package_checkout, working):
        (root / "deployment").mkdir(parents=True)
        (root / paths.CHECKOUT_MARKER).write_text("", encoding="utf-8")
    monkeypatch.chdir(working)
    monkeypatch.setattr(paths, "SOURCE_ROOT", package_checkout)
    assert paths.checkout_root("an operation") == package_checkout
    monkeypatch.setattr(paths, "SOURCE_ROOT", tmp_path / "site-packages")
    assert paths.checkout_root("an operation") == working
    monkeypatch.chdir(tmp_path)
    with pytest.raises(FileNotFoundError, match="^an operation requires a SynthRAN"):
        paths.checkout_root("an operation")


def test_checkout_only_operations_fail_when_they_run_not_on_import(
    tmp_path, monkeypatch
):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(paths, "SOURCE_ROOT", tmp_path / "site-packages")
    for operation, purpose in (
        (lambda: scenario._topology_source({}), "the default topology"),
        (lambda: scenario._ue_catalog_source({}), "the default UE catalog"),
        (
            lambda: scenario._network_profile_source({"network_profile": "x"}),
            "the default network profile",
        ),
        (pos.state_path, "the POS reservation state"),
        (
            lambda: inventory._main(["absent.yml", "run"]),
            "rendering the deployment inventory",
        ),
    ):
        with pytest.raises(FileNotFoundError) as raised:
            operation()
        assert str(raised.value).startswith(
            f"{purpose} requires a SynthRAN source checkout"
        )
    assert list(tmp_path.iterdir()) == []
    # Explicit files never need the checkout.
    assert scenario._topology_source({"topology_file": "/x/topology.yml"}) == Path(
        "/x/topology.yml"
    )


def test_explicit_scenario_files_stay_relative_to_the_scenario(tmp_path, monkeypatch):
    directory = tmp_path / "scenarios"
    directory.mkdir()
    shutil.copyfile(ROOT / "deployment/topology.yml", directory / "topology.yml")
    document = _supported_fixture()
    document["deployment"]["topology_file"] = "topology.yml"
    source = directory / "scenario.yml"
    source.write_text(yaml.safe_dump(document), encoding="utf-8")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    loaded = scenario.load_scenario(source, deployment_only=True)
    assert loaded["deployment"]["topology_file"] == str(directory / "topology.yml")
    assert loaded["_source_directory"] == str(directory)
    assert list(elsewhere.iterdir()) == []


def test_sealed_deployment_holds_no_checkout_or_working_location(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    row = software_policy.software_rows("debug", "oai-oai-rfsim")[0]
    sealed = json.dumps(software_evidence.canonical_deployment(row, 10))
    assert str(ROOT) not in sealed
    assert str(tmp_path) not in sealed
    assert str(Path.home()) not in sealed


def test_deploy_script_refuses_another_working_directory(tmp_path):
    completed = subprocess.run(
        ["bash", str(ROOT / "deploy.sh"), "--config", "scenario.yml", "--no-input"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 2
    assert completed.stderr == (
        f"deploy.sh must be run from its checkout root: cd {ROOT.resolve()}\n"
    )
    assert list(tmp_path.iterdir()) == []


def test_path_rules_are_recorded():
    text = RECORD.read_text(encoding="utf-8")
    for marker in (
        "`checkout_root`",
        f"`{paths.CHECKOUT_MARKER}`",
        "`_source_directory`",
        "chdir",
        "deploy.sh",
        "installed_package_smoke.py",
    ):
        assert marker in text, marker


def _delivery_records(model: Path, directory: Path, *, tamper: str | None = None):
    """Publisher and collector records that deliver every modelled event."""
    start = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
    events = [
        json.loads(line)
        for line in (model / "events.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ]
    publisher, broker = [], []
    for event in events:
        planned = start + timedelta(seconds=event["time_offset_s"])
        sent = planned + timedelta(milliseconds=1)
        payload = hashlib.sha256(event["payload"].encode()).hexdigest()
        publisher.append(
            {
                "record_type": "publish",
                "event_id": event["event_id"],
                "device": event["device"],
                "accepted": True,
                "acknowledged": True,
                "planned_utc": planned.isoformat(),
                "sent_utc": sent.isoformat(),
                "release_error_s": 0.001,
            }
        )
        broker.append(
            {
                "record_type": "receipt",
                "event_id": event["event_id"],
                "device": event["device"],
                "topic": event["topic"],
                "payload_sha256": "0" * 64 if event["event_id"] == tamper else payload,
                "received_utc": (sent + timedelta(milliseconds=20)).isoformat(),
            }
        )
    for name, rows in (("publisher.jsonl", publisher), ("broker.jsonl", broker)):
        (directory / name).write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8"
        )
    return [event["event_id"] for event in events]


def test_model_workload_and_results_run_outside_the_checkout(tmp_path):
    def synthran(*argv):
        return subprocess.run(
            [sys.executable, "-m", "synthran", *argv],
            capture_output=True,
            text=True,
            cwd=tmp_path,
            env={**os.environ, "PYTHONPATH": str(ROOT)},
            check=False,
        )

    reference = ROOT / "synthran/configs/reference.yml"
    modelled = synthran("model", "run", "--config", str(reference), "--output", "model")
    assert modelled.returncode == 0, modelled.stderr
    validated = synthran("workload", "validate", "--source", "model")
    assert validated.returncode == 0, validated.stderr
    events = _delivery_records(tmp_path / "model", tmp_path)
    assert json.loads(validated.stdout)["event_count"] == len(events) > 0

    arguments = [
        "results",
        "reconcile",
        "--expected",
        "model/events.jsonl",
        "--publisher",
        "publisher.jsonl",
        "--broker",
        "broker.jsonl",
    ]
    reconciled = synthran(*arguments)
    assert reconciled.returncode == 0, reconciled.stderr
    summary = json.loads((tmp_path / "summary.json").read_text(encoding="utf-8"))
    assert json.loads(reconciled.stdout) == summary
    delivery = summary["five_g"]
    assert delivery["input"] == delivery["published"] == delivery["received"]
    assert delivery["input"] == len(events)
    assert delivery["transport_lost"] == []
    assert delivery["receipt_integrity_mismatch_event_ids"] == []
    assert delivery["receipt_payloads_verified"] is True
    assert summary["deployment_identity"]["verified"] is False

    _delivery_records(tmp_path / "model", tmp_path, tamper=events[0])
    tampered = synthran(*arguments, "--output", "tampered.json")
    assert tampered.returncode == 0, tampered.stderr
    delivery = json.loads(tampered.stdout)["five_g"]
    assert delivery["receipt_integrity_mismatch_event_ids"] == [events[0]]
    assert events[0] in delivery["not_received_by_collection_end"]

    refused = synthran(*arguments, "--require-deployment-identity")
    assert refused.returncode == 1
    assert refused.stderr.startswith(
        "synthran results reconcile: error: result reconciliation refused: "
        "service readiness evidence is incomplete"
    )
    assert "Traceback" not in refused.stderr
