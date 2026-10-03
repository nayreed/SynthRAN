"""The module inventory records every caller a package move must update."""

from __future__ import annotations

import ast
from pathlib import Path
import re
import tomllib
import unittest

import yaml

from tests.fixtures.source_analysis import (
    ROOT,
    FROZEN_PREFIXES,
    module_files,
    module_name,
    module_references,
    non_frozen_modules,
    parse,
    referenced_private_names,
    tracked_files,
)

INVENTORY = ROOT / "docs/architecture/module-inventory.yml"
LAYERS = {
    "package",
    "core",
    "testbed",
    "composition",
    "workload",
    "services",
    "execution",
    "agents",
    "results",
    "qualification",
    "compatibility",
}
_PATH_REFERENCE = re.compile(r"\bsynthran/[A-Za-z0-9_/]+\.py\b")
_STATE_PATH = re.compile(r"(^|/)\.synthran(/|$)|^/run/lock|\.lock$")
_HOST_EXECUTION = re.compile(
    r"synthran_source_root[^\n]*?/(synthran/[A-Za-z0-9_/]+\.py)"
)
# Records of what happened; module names there are history, not callers.
_HISTORICAL = ("docs/roadmap/", "docs/architecture/", "docs/ci/baseline-inventory.yml")
_TEXT_SUFFIXES = {
    ".cfg",
    ".cff",
    ".csv",
    ".in",
    ".j2",
    ".json",
    ".md",
    ".py",
    ".sh",
    ".toml",
    ".yaml",
    ".yml",
}


def _caller_files() -> list[str]:
    files = []
    for relative in tracked_files("."):
        if relative.startswith(("tests/", *_HISTORICAL, *FROZEN_PREFIXES)):
            continue
        if relative.startswith("synthran/") and relative.endswith(".py"):
            continue
        if Path(relative).suffix not in _TEXT_SUFFIXES:
            continue
        files.append(relative)
    return files


def external_callers() -> dict[str, list[str]]:
    callers: dict[str, set[str]] = {}
    for relative in _caller_files():
        try:
            text = (ROOT / relative).read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        names = module_references(text)
        names |= {
            module_name(path)
            for path in _PATH_REFERENCE.findall(text)
            if module_name(path) in module_files()
        }
        for name in names:
            callers.setdefault(name, set()).add(relative)
    return {name: sorted(files) for name, files in callers.items()}


def host_executed_files() -> set[str]:
    """Package files that Ansible copies or runs on a remote host by path."""

    found = set()
    for relative in tracked_files("synthran", "deployment"):
        if relative.endswith((".yml", ".yaml")):
            text = (ROOT / relative).read_text(encoding="utf-8")
            found.update(_HOST_EXECUTION.findall(text))
    return found


def state_paths(name: str) -> list[str]:
    values = set()
    for node in ast.walk(parse(module_files()[name])):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if _STATE_PATH.search(node.value):
                values.add(node.value)
    return sorted(values)


def has_main_guard(name: str) -> bool:
    for node in parse(module_files()[name]).body:
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Compare)
            and isinstance(node.test.left, ast.Name)
            and node.test.left.id == "__name__"
        ):
            return True
    return False


def observed_modules() -> dict[str, dict]:
    callers = external_callers()
    private = referenced_private_names()
    host = host_executed_files()
    observed = {}
    for name in non_frozen_modules():
        path = module_files()[name]
        observed[name] = {
            "path": path,
            "entrypoint": has_main_guard(name),
            "host_executed": path in host,
            "callers": callers.get(name, []),
            "state_paths": state_paths(name),
            "test_private_names": private.get(name, []),
        }
    return observed


def _package_data() -> dict[str, list[str]]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return project["tool"]["setuptools"]["package-data"]


class ModuleInventoryTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.inventory = yaml.safe_load(INVENTORY.read_text(encoding="utf-8"))

    def test_every_non_frozen_module_is_inventoried_once(self) -> None:
        self.assertEqual(
            sorted(self.inventory["modules"]),
            non_frozen_modules(),
            "add or remove module-inventory.yml entries with the module",
        )

    def test_computed_facts_match_the_source(self) -> None:
        observed = observed_modules()
        for name, record in self.inventory["modules"].items():
            with self.subTest(module=name):
                recorded = {key: record.get(key) for key in observed[name]}
                self.assertEqual(recorded, observed[name])

    def test_owner_and_destination_are_declared(self) -> None:
        for name, record in self.inventory["modules"].items():
            with self.subTest(module=name):
                self.assertIn(record["layer"], LAYERS)
                destination = record["destination"]
                self.assertTrue(
                    destination.startswith("synthran/") and destination.endswith(".py"),
                    destination,
                )
                self.assertFalse(destination.startswith(FROZEN_PREFIXES))
                for consumer in record.get("stdout_consumers", []):
                    self.assertIn(consumer, record["callers"])

    def test_host_executed_files_are_agents(self) -> None:
        for name, record in self.inventory["modules"].items():
            if record["host_executed"]:
                self.assertEqual(record["layer"], "agents", name)

    def test_package_data_is_inventoried_and_resolves(self) -> None:
        recorded = self.inventory["package_data"]
        self.assertEqual(recorded, _package_data())
        tracked = [
            path for path in tracked_files("synthran") if not path.endswith(".py")
        ]
        covered = set()
        unmatched = []
        for package, patterns in recorded.items():
            base = package.replace(".", "/") + "/"
            for pattern in patterns:
                matches = {
                    path
                    for path in tracked
                    if path.startswith(base)
                    and _glob(pattern).fullmatch(path.removeprefix(base))
                }
                if not matches:
                    unmatched.append(f"{package}:{pattern}")
                covered |= matches
        self.assertEqual(sorted(set(tracked) - covered), [])
        self.assertEqual(unmatched, self.inventory["package_data_without_files"])


def _glob(pattern: str) -> re.Pattern[str]:
    expression = ""
    index = 0
    while index < len(pattern):
        if pattern.startswith("**/", index):
            expression += "(?:.*/)?"
            index += 3
        elif pattern[index] == "*":
            expression += "[^/]*"
            index += 1
        else:
            expression += re.escape(pattern[index])
            index += 1
    return re.compile(expression)


if __name__ == "__main__":
    unittest.main()
