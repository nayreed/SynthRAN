"""Path resolution follows docs/architecture/paths.md, whatever the working directory."""

from __future__ import annotations

import ast
import json
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

from synthran import qualification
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
        for row in qualification.load_matrix()["rows"]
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
