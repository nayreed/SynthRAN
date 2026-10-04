"""One ``synthran`` command runs every supported package command."""

from __future__ import annotations

import ast
import importlib
import os
import subprocess
import sys

import pytest
import yaml

from synthran import cli
from synthran.commands import owner_main
from tests.fixtures.source_analysis import ROOT, module_files, parse
from tests.test_interface_contracts import CLI_ENTRYPOINTS

INVENTORY = ROOT / "docs/architecture/module-inventory.yml"

DELEGATED = [
    (area, command, owner)
    for area, owned in cli.DELEGATED.items()
    for command, (owner, _) in owned.items()
]
# Run from the command line under another name, which their parser keeps.
OWN_PROGRAM = {"synthran.testbed.teardown.controller": "./teardown.sh"}
# Command modules that synthran runs itself rather than through their main.
NATIVE = {"synthran.cli", "synthran.execution.runner"}
# Entrypoints that run another module's main.
SAME_MAIN = {"synthran.qualification": "synthran.qualification.matrix"}


def _run(*argv, cwd=None):
    environment = {**os.environ, "PYTHONPATH": str(ROOT)}
    return subprocess.run(
        [sys.executable, "-m", "synthran", *argv],
        capture_output=True,
        text=True,
        cwd=cwd,
        env=environment,
        check=False,
    )


def _program(owner: str) -> str:
    """The ``program`` the owner's ``main`` reports failures under."""
    module = importlib.import_module(owner).main.__module__
    (main,) = [
        node
        for node in parse(module_files()[module]).body
        if isinstance(node, ast.FunctionDef) and node.name == "main"
    ]
    (program,) = [
        keyword.value.value
        for node in ast.walk(main)
        if isinstance(node, ast.Call)
        for keyword in node.keywords
        if keyword.arg == "program"
    ]
    return program


def test_every_package_command_has_one_synthran_spelling():
    owners = [owner for _, _, owner in DELEGATED]
    assert len(owners) == len(set(owners))
    layers = {
        name: record["layer"]
        for name, record in yaml.safe_load(INVENTORY.read_text(encoding="utf-8"))[
            "modules"
        ].items()
    }
    for name, owner in SAME_MAIN.items():
        assert importlib.import_module(name).main is importlib.import_module(owner).main
    package_commands = {
        SAME_MAIN.get(name, name)
        for name in CLI_ENTRYPOINTS
        if layers[name] not in {"agents", "compatibility"}
    }
    assert package_commands == set(owners) | NATIVE


@pytest.mark.parametrize(("area", "command", "owner"), DELEGATED)
def test_delegated_commands_report_and_parse_under_their_spelling(area, command, owner):
    spelling = f"synthran {area} {command}"
    assert _program(owner) == spelling
    assert owner_main(owner) is importlib.import_module(owner).main
    assert cli.delegated_owner([area, command, "--anything"]) == owner
    completed = _run(area, command, "--help")
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout.startswith(f"usage: {OWN_PROGRAM.get(owner, spelling)} "), (
        completed.stdout
    )


def test_delegated_commands_are_listed_without_importing_their_owners():
    probe = (
        "import sys; from synthran import cli; cli.parser(); "
        "print(sorted(m for m in sys.modules if m.startswith("
        "('synthran.testbed', 'synthran.qualification', 'synthran.results', "
        "'synthran.execution'))))"
    )
    completed = subprocess.run(
        [sys.executable, "-c", probe],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        check=True,
    )
    assert completed.stdout.strip() == "[]"
    listing = _run("testbed", "--help")
    assert listing.returncode == 0
    for command in cli.DELEGATED["testbed"]:
        assert command in listing.stdout


def test_owner_status_and_failure_line_reach_the_caller(tmp_path):
    failed = _run("testbed", "stages", "--run-dir", "absent", cwd=tmp_path)
    assert failed.returncode == 1
    assert failed.stderr == (
        "synthran testbed stages: error: deployment run directory not found: absent\n"
    )
    usage = _run("qualify", "matrix", "--row-id", cwd=tmp_path)
    assert usage.returncode == 2
    assert usage.stderr.startswith("usage: synthran qualify matrix ")
    with pytest.raises(ValueError, match="no synthran command is owned by x"):
        owner_main("x")
    unknown = _run("testbed", "absent", cwd=tmp_path)
    assert unknown.returncode == 2
    assert "invalid choice: 'absent'" in unknown.stderr
    assert list(tmp_path.iterdir()) == []


def test_running_an_execution_module_imports_it_once():
    completed = subprocess.run(
        [sys.executable, "-W", "error", "-m", "synthran.execution.path", "--help"],
        capture_output=True,
        text=True,
        env={**os.environ, "PYTHONPATH": str(ROOT)},
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""


def test_command_map_is_recorded():
    text = (ROOT / "docs/architecture/layout.md").read_text(encoding="utf-8")
    for area, command, owner in DELEGATED:
        assert f"| `synthran {area} {command}` | `{owner}`" in text, command
