"""Failure reporting follows docs/architecture/failures.md."""

from __future__ import annotations

import ast
import importlib
import re
import unittest

import yaml

from synthran.core.errors import SynthranError, run_command
from tests.fixtures.source_analysis import ROOT, module_files, non_frozen_modules, parse
from tests.test_interface_contracts import CLI_ENTRYPOINTS

RECORD = ROOT / "docs/architecture/failures.md"
INVENTORY = ROOT / "docs/architecture/module-inventory.yml"
# Functions that write a failure record and the module that holds them.
RECORD_PRODUCERS = {
    "synthran.execution.runner": ["_execute"],
    "synthran.qualification.campaign.base": ["fail_campaign"],
    "synthran.testbed.reservation.pos": ["_prepare_fresh_node", "execute"],
}


def _layers() -> dict[str, str]:
    inventory = yaml.safe_load(INVENTORY.read_text(encoding="utf-8"))
    return {name: record["layer"] for name, record in inventory["modules"].items()}


def _function(module: str, name: str) -> ast.FunctionDef:
    (found,) = [
        node
        for node in parse(module_files()[module]).body
        if isinstance(node, ast.FunctionDef) and node.name == name
    ]
    return found


class FailureReportingTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.record = RECORD.read_text(encoding="utf-8")
        cls.layers = _layers()

    def test_package_exceptions_share_the_base_and_keep_their_ancestry(self) -> None:
        documented = set(re.findall(r"^\| `(\w+)` \| `([\w.]+)` \|", self.record, re.M))
        found = set()
        for name in non_frozen_modules():
            if self.layers[name] in {"compatibility", "agents"}:
                continue
            classes = [
                node.name
                for node in parse(module_files()[name]).body
                if isinstance(node, ast.ClassDef) and node.bases
            ]
            if not classes:
                continue
            # Only modules that define classes are imported, so importing a
            # submodule never rebinds a same-named package attribute here.
            module = importlib.import_module(name)
            for attribute in classes:
                value = getattr(module, attribute)
                if not issubclass(value, BaseException) or value is SynthranError:
                    continue
                found.add((attribute, name))
                with self.subTest(exception=f"{name}.{attribute}"):
                    self.assertTrue(issubclass(value, SynthranError))
                    self.assertTrue(issubclass(value, (RuntimeError, ValueError)))
        self.assertEqual(found, documented)

    def test_every_package_command_runs_inside_the_failure_boundary(self) -> None:
        for name in sorted(CLI_ENTRYPOINTS):
            if self.layers[name] in {"agents", "compatibility"}:
                continue
            with self.subTest(command=name):
                owner = importlib.import_module(name).main.__module__
                main = _function(owner, "main")
                calls = [
                    node
                    for node in ast.walk(main)
                    if isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id == "run_command"
                ]
                self.assertEqual(len(calls), 1)
                (program,) = [
                    keyword.value.value
                    for keyword in calls[0].keywords
                    if keyword.arg == "program"
                    and isinstance(keyword.value, ast.Constant)
                ] or ["synthran"]
                self.assertTrue(program.startswith("synthran"), program)
                self.assertIs(importlib.import_module(owner).run_command, run_command)

    def test_every_failure_record_producer_adds_its_detail(self) -> None:
        for module, functions in RECORD_PRODUCERS.items():
            self.assertIn(f"`{module}`", self.record)
            for function in functions:
                with self.subTest(producer=f"{module}.{function}"):
                    called = {
                        node.func.id
                        for node in ast.walk(_function(module, function))
                        if isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name)
                    }
                    self.assertIn("failure_detail", called)

    def test_host_agents_stay_outside_the_boundary(self) -> None:
        for name, layer in self.layers.items():
            if layer != "agents":
                continue
            with self.subTest(agent=name):
                source = (ROOT / module_files()[name]).read_text(encoding="utf-8")
                self.assertNotIn("synthran.core", source)


if __name__ == "__main__":
    unittest.main()
