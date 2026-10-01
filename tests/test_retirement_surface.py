#!/usr/bin/env python3
"""Prove the retired campaign product has zero active repository reachability."""

from __future__ import annotations

import argparse
import ast
from pathlib import Path
import re
import subprocess
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]

RETIRED = (
    "Experiments/",
    "experiment.sh",
    "synthran/experiments.py",
    "synthran/experiment_runtime/",
    "synthran/experiment_environment.py",
)
RETIRED_MODULES = (
    "synthran.experiments",
    "synthran.experiment_runtime",
    "synthran.experiment_environment",
    "Experiments",
)
HISTORY = {
    "docs/roadmap/experiment-retirement-gate0.md",
    "docs/roadmap/experiment-retirement-gate0-inventory.yml",
    "docs/roadmap/experiment-retirement-function-audit.md",
    "docs/roadmap/experiment-retirement.md",
}
TEXT_SUFFIXES = {".py", ".yml", ".yaml", ".toml", ".md", ".sh", ".cff"}
CLI_FORBIDDEN = {
    "experiment",
    "experiments",
    "campaign",
    "campaigns",
    "calibrate",
    "calibration",
    "confirmation",
    "ex1",
    "ex2",
    "ex3",
    "ex4",
    "ex5",
    "ex6",
    "ex7",
}
REQUIRED_TOP_LEVEL_CLI = {"reader", "model", "workload", "results"}
FORWARD_ISSUES = {"111", "112", "113", "123"}


def _git_files(root: Path) -> list[str]:
    return subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=root,
        text=True,
        capture_output=True,
        check=True,
    ).stdout.splitlines()


def _is_retired_module(name: str) -> bool:
    return any(
        name == module or name.startswith(module + ".") for module in RETIRED_MODULES
    )


def _retired_import_failures(relative: str, text: str) -> list[str]:
    try:
        tree = ast.parse(text, filename=relative)
    except SyntaxError:
        return []
    failures: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if _is_retired_module(alias.name):
                    failures.append(
                        f"{relative}:{node.lineno}: retired import {alias.name}"
                    )
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            if _is_retired_module(module):
                failures.append(
                    f"{relative}:{node.lineno}: retired import from {module}"
                )
            if module == "synthran":
                for alias in node.names:
                    candidate = f"synthran.{alias.name}"
                    if _is_retired_module(candidate):
                        failures.append(
                            f"{relative}:{node.lineno}: retired import {candidate}"
                        )
    return failures


def _cli_failures(root: Path) -> list[str]:
    from synthran.cli import parser

    cli = parser()
    failures: list[str] = []
    top_level: set[str] = set()

    def walk(current: argparse.ArgumentParser, path: tuple[str, ...] = ()) -> None:
        for action in current._actions:
            if not isinstance(action, argparse._SubParsersAction):
                continue
            for name, child in action.choices.items():
                normalized = name.lower().replace("_", "-")
                tokens = set(filter(None, re.split(r"[-_.]+", normalized)))
                if not path:
                    top_level.add(name)
                if normalized in CLI_FORBIDDEN or tokens & CLI_FORBIDDEN:
                    failures.append(
                        "supported CLI exposes retired campaign command: "
                        + " ".join((*path, name))
                    )
                walk(child, (*path, name))

    walk(cli)
    missing = sorted(REQUIRED_TOP_LEVEL_CLI - top_level)
    if missing:
        failures.append(
            "supported CLI is missing permanent area(s): " + ", ".join(missing)
        )
    return failures


def _package_failures(root: Path) -> list[str]:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    failures: list[str] = []

    scripts = data.get("project", {}).get("scripts", {})
    for name, target in scripts.items():
        value = f"{name} {target}".lower()
        if "experiment" in value or "campaign" in value:
            failures.append(
                f"pyproject script exposes retired campaign surface: {name}"
            )

    extras = data.get("project", {}).get("optional-dependencies", {})
    for name in extras:
        lower = str(name).lower()
        if "experiment" in lower or "campaign" in lower:
            failures.append(
                f"pyproject optional dependency retains campaign naming: {name}"
            )

    package_data = data.get("tool", {}).get("setuptools", {}).get("package-data", {})
    for package, patterns in package_data.items():
        values = patterns if isinstance(patterns, list) else [patterns]
        for pattern in values:
            rendered = f"{package}/{pattern}"
            if any(marker.rstrip("/") in rendered for marker in RETIRED):
                failures.append(
                    "pyproject package data includes retired runtime: " + rendered
                )
    return failures


def _workflow_failures(root: Path) -> list[str]:
    failures: list[str] = []
    workflows = root / ".github" / "workflows"
    if not workflows.is_dir():
        return failures
    forbidden = (*RETIRED, *RETIRED_MODULES)
    for source in sorted(workflows.glob("*.y*ml")):
        text = source.read_text(encoding="utf-8")
        for marker in forbidden:
            if marker in text:
                failures.append(
                    f"{source.relative_to(root)}: workflow depends on retired {marker}"
                )
    return failures


def _active_doc_failures(root: Path) -> list[str]:
    failures: list[str] = []
    candidates = [root / "README.md", root / "CONTRIBUTING.md"]
    docs = root / "docs"
    if docs.is_dir():
        candidates.extend(sorted(docs.rglob("*.md")))
    product_markers = (
        *RETIRED,
        "synthran.experiments",
        "synthran.experiment_runtime",
        "synthran.experiment_environment",
        "Experiment layer (under construction)",
        "scientific campaign follows a prospective lifecycle",
        "versioned Experiment 1 design lives",
    )
    for source in candidates:
        if not source.is_file():
            continue
        relative = source.relative_to(root).as_posix()
        if relative in HISTORY:
            continue
        text = source.read_text(encoding="utf-8")
        for marker in product_markers:
            if marker in text:
                failures.append(
                    f"{relative}: active documentation presents retired product marker {marker}"
                )
        if re.search(r"\b(?:Ex[1-7]|Experiment\s+[1-7])\b", text):
            failures.append(
                f"{relative}: active documentation presents a fixed retired campaign"
            )
    return failures


def _gateway_boundary_failures(root: Path) -> list[str]:
    failures: list[str] = []
    composition = (root / "synthran" / "composition" / "readers.py").read_text(
        encoding="utf-8"
    )
    composition_tree = ast.parse(composition)
    composition_strings = [
        node.value
        for node in ast.walk(composition_tree)
        if isinstance(node, ast.Constant) and isinstance(node.value, str)
    ]
    composition_text = "\n".join(composition_strings)
    if (
        "competing authorities" not in composition_text
        or "gateway" not in composition_strings
    ):
        failures.append(
            "reader composition no longer explicitly rejects sensor gateway authority"
        )
    if "must contain exactly one 'ue' reference" not in composition_text:
        failures.append(
            "reader composition no longer requires explicit reader-to-UE authority"
        )

    bridge = (root / "synthran" / "ambient_iot" / "bridge.py").read_text(
        encoding="utf-8"
    )
    if re.search(r"\bgateway\s*=\s*reader_ues(?:\.get)?", bridge):
        failures.append(
            "Ambient-IoT bridge aliases an explicitly selected cellular UE as gateway"
        )
    if "ue_device = reader_ues.get(reader)" not in bridge:
        failures.append(
            "Ambient-IoT bridge does not keep composed UE identity explicit"
        )

    execution = root / "synthran" / "execution"
    gateway_access = (
        '.get("gateway")',
        ".get('gateway')",
        '["gateway"]',
        "['gateway']",
    )
    for source in sorted(execution.rglob("*.py")):
        text = source.read_text(encoding="utf-8")
        if any(marker in text for marker in gateway_access):
            failures.append(
                f"{source.relative_to(root)}: execution derives state from sensor gateway"
            )
    return failures


def _forward_authority_failures(root: Path) -> list[str]:
    readme = (root / "README.md").read_text(encoding="utf-8")
    match = re.search(
        r"Forward architecture belongs to (?P<body>.+?)(?:\n\n|$)",
        readme,
        flags=re.DOTALL,
    )
    if match is None:
        return ["README does not declare the forward architecture authority"]
    issues = set(re.findall(r"#(\d+)", match.group("body")))
    if issues != FORWARD_ISSUES:
        return [
            "README forward architecture authority must be exactly "
            "#111/#112/#113/#123; found "
            + ", ".join("#" + issue for issue in sorted(issues))
        ]
    return []


def failures(root: Path = ROOT) -> list[str]:
    failures: list[str] = []
    for relative in RETIRED:
        if (root / relative).exists():
            failures.append("retired product exists: " + relative)

    files = _git_files(root)
    forbidden_text = (
        *RETIRED,
        "synthran.experiments",
        "synthran.experiment_runtime",
        "synthran.experiment_environment",
        "from Experiments",
        "import Experiments",
    )
    for relative in sorted(set(files)):
        source = root / relative
        if (
            not source.is_file()
            or relative in HISTORY
            or relative
            in {"tools/check_retirement.py", "tests/test_retirement_surface.py"}
        ):
            continue
        if source.suffix not in TEXT_SUFFIXES:
            continue
        text = source.read_text(encoding="utf-8")
        if source.suffix == ".py":
            failures.extend(_retired_import_failures(relative, text))
        for marker in forbidden_text:
            if marker in text:
                failures.append(f"{relative}: retired dependency {marker}")

    failures.extend(_cli_failures(root))
    failures.extend(_package_failures(root))
    failures.extend(_workflow_failures(root))
    failures.extend(_active_doc_failures(root))
    failures.extend(_gateway_boundary_failures(root))
    failures.extend(_forward_authority_failures(root))
    return sorted(set(failures))


class RetirementSurfaceTests(unittest.TestCase):
    def test_current_repository_has_zero_active_reachability(self):
        self.assertEqual(failures(ROOT), [])

    def test_ast_guard_rejects_retired_import_forms(self):
        retired_leaf = "experiments"
        module = "synthran." + retired_leaf
        source = "\n".join(
            (
                "import " + module,
                "from synthran import " + retired_leaf,
            )
        )
        failures = _retired_import_failures("sample.py", source)
        self.assertEqual(len(failures), 2)

    def test_cli_exposes_only_permanent_product_areas_at_top_level(self):
        self.assertEqual(_cli_failures(ROOT), [])

    def test_package_workflow_docs_and_forward_authority_are_clean(self):
        self.assertEqual(_package_failures(ROOT), [])
        self.assertEqual(_workflow_failures(ROOT), [])
        self.assertEqual(_active_doc_failures(ROOT), [])
        self.assertEqual(_forward_authority_failures(ROOT), [])

    def test_execution_does_not_use_sensor_gateway_as_cellular_authority(self):
        self.assertEqual(_gateway_boundary_failures(ROOT), [])


if __name__ == "__main__":
    unittest.main()
