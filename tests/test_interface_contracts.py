"""Goldens for public exports, command-line surfaces and canonical decisions."""

from __future__ import annotations

import argparse
import ast
import contextlib
import importlib
import io
import inspect
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import yaml

from tests.fixtures.reader_path import executions, service
from tests.fixtures.source_analysis import (
    ROOT,
    module_files,
    non_frozen_modules,
    parse,
    referenced_private_names,
)

GOLDEN = ROOT / "tests/fixtures/goldens/interfaces.json"
COMPATIBILITY = ROOT / "docs/architecture/compatibility.yml"
HOME = str(Path.home())
SIMPLE_TYPES = (str, int, float, bool, type(None))

# Every module with a command-line entrypoint and the callable that parses argv.
CLI_ENTRYPOINTS = {
    "synthran.testbed.acceptance": "main",
    "synthran.results.archive_cli": "main",
    "synthran.cli": "main",
    "synthran.qualification.controller": "main",
    "synthran.deployment_evidence": "main",
    "synthran.testbed.state": "main",
    "synthran.execution.path": "main",
    "synthran.agents.route": "main",
    "synthran.execution.runner": "main",
    "synthran.execution.translation": "main",
    "synthran.agents.wrong_route": "main",
    "synthran.testbed.support.image_digest": "main",
    "synthran.testbed.inventory": "main",
    "synthran.testbed.support.phase_timing": "main",
    "synthran.testbed.support.reference_checkout": "main",
    "synthran.testbed.support.stages": "main",
    "synthran.qualification.campaign.physical": "main",
    "synthran.testbed.support.provenance": "main",
    "synthran.qualification": "main",
    "synthran.testbed.reservation.pos": "main",
    "synthran.testbed.support.result_safety": "main",
    "synthran.testbed.support.runtime": "main",
    "synthran.qualification.baseline": "main",
    "synthran.qualification.campaign.software": "main",
    "synthran.testbed.teardown.controller": "main",
    "synthran.agents.publisher_cleanup": "main",
}
# Executed as `python -m`, but without command-line arguments.
ARGUMENTLESS_ENTRYPOINTS: set[str] = set()

# Characterized command outcomes: argv relative to an empty working directory.
COMMAND_CASES = {
    "synthran.testbed.acceptance": [
        [
            "validate-evidence",
            "--candidate",
            "absent.json",
            "--evidence",
            "absent.json",
        ],
        ["provisioning-complete"],
        [
            "fail",
            "--candidate",
            "absent.json",
            "--phase",
            "deploy",
            "--exit-code",
            "3",
            "--reason",
            "fixture",
        ],
        [
            "provisioning-complete",
            "--candidate",
            "absent.json",
            "--evidence",
            "absent.json",
            "--run-dir",
            ".",
            "--private-dir",
            ".",
        ],
    ],
    "synthran.cli": [[], ["workload", "validate", "--source", "absent"], ["results"]],
    "synthran.qualification.controller": [[]],
    "synthran.deployment_evidence": [
        ["--candidate", "absent.json", "--evidence", "absent.json"]
    ],
    "synthran.testbed.state": [
        ["resolve"],
        ["resolve", "--source", "absent.yml", "--output", "out.yml"],
    ],
    "synthran.execution.path": [
        [
            "prepare",
            "--executions",
            "absent",
            "--service-intent",
            "absent",
            "--service-observation",
            "absent",
            "--service-output",
            "out",
            "--plan-output",
            "out",
        ]
    ],
    "synthran.testbed.support.image_digest": [
        ["--repository", "Not A Repository", "--tag", "v1"]
    ],
    "synthran.testbed.inventory": [["absent.yml", "run"]],
    "synthran.testbed.support.phase_timing": [[]],
    "synthran.qualification": [
        ["--row-id", "absent-row"],
        ["--github-matrix", "--row-id", "x"],
        ["--github-matrix"],
        ["--row-id", "oai-oai-rfsim"],
    ],
    "synthran.testbed.support.result_safety": [
        ["--run-dir", "absent", "--private-dir", "absent"]
    ],
    "synthran.testbed.support.runtime": [[], ["deployment"]],
    "synthran.testbed.support.stages": [["--run-dir", "absent"]],
    "synthran.agents.publisher_cleanup": [["--marker", "relative/publisher.jsonl"]],
}


def _path_plan_inputs(directory: Path) -> None:
    intent, sealed = service()
    (directory / "executions.json").write_text(json.dumps(executions()), "utf-8")
    (directory / "intent.json").write_text(json.dumps(intent), "utf-8")
    observation = {
        "service_id": intent["service_id"],
        "placement_host": intent["placement"]["host"],
        "port": intent["port"],
        "protocol": intent["protocol"],
        "topic_prefix": intent["topic_prefix"],
        "resolved_address": sealed["endpoint"]["address"],
        "local_addresses": ["172.28.2.77"],
        "observed_at": "2026-09-28T23:51:00Z",
    }
    (directory / "observation.json").write_text(json.dumps(observation), "utf-8")


def _workload_bundle(directory: Path) -> None:
    from tests.test_hash_contracts import _workload_bundle as build

    build(directory, 2)


# Successful commands that need input files in their working directory.
PREPARED_CASES = {
    "synthran.execution.path": [
        (
            _path_plan_inputs,
            [
                "prepare",
                "--executions",
                "executions.json",
                "--service-intent",
                "intent.json",
                "--service-observation",
                "observation.json",
                "--service-output",
                "service.json",
                "--plan-output",
                "plan.json",
            ],
        )
    ],
    "synthran.cli": [
        (_workload_bundle, ["workload", "validate", "--source", "bundle-v2"]),
    ],
}
# Field names of failure and recovery records come from these markers.
_FAILURE_MARKER = re.compile(r"(?:^|[-_])(?:failure|failed_at|recovery|recovered_at)\b")
_FAILURE_NAME = re.compile(r"fail|recover")


class _Captured(Exception):
    def __init__(self, parser: argparse.ArgumentParser) -> None:
        super().__init__(parser.prog)
        self.parser = parser


def _normalize(text: str) -> str:
    text = re.sub(r" at 0x[0-9a-f]+>", ">", text)
    # Python 3.13 reports pathlib classes from their private implementation module.
    text = text.replace("pathlib._local.", "pathlib.")
    # Warnings name a frozen standard-library frame whose line varies by version.
    text = re.sub(r"<frozen (\w+)>:\d+:", r"<frozen \1>:", text)
    return text.replace(str(ROOT), "<root>").replace(HOME, "<home>")


def _value(value):
    if isinstance(value, SIMPLE_TYPES):
        return _normalize(value) if isinstance(value, str) else value
    if isinstance(value, Path):
        return {"path": _normalize(str(value))}
    if isinstance(value, re.Pattern):
        return {"pattern": value.pattern}
    if isinstance(value, (tuple, list)):
        return [_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return {"set": sorted(_value(item) for item in value)}
    if isinstance(value, dict):
        return {str(key): _value(item) for key, item in value.items()}
    return {"type": type(value).__name__}


def _signature(function) -> str:
    try:
        return _normalize(str(inspect.signature(function)))
    except (TypeError, ValueError):
        return "<unavailable>"


def _describe(name: str, value) -> dict | None:
    if inspect.ismodule(value):
        return None
    if inspect.isclass(value):
        if not value.__module__.startswith("synthran"):
            return None
        methods = {
            method: _signature(member)
            for method, member in vars(value).items()
            if inspect.isfunction(member)
            and (not method.startswith("_") or method == "__init__")
        }
        return {
            "kind": "class",
            "defined_in": value.__module__,
            "bases": [
                f"{base.__module__}.{base.__qualname__}" for base in value.__bases__
            ],
            "methods": methods,
        }
    if callable(value):
        module = getattr(value, "__module__", "") or ""
        if not module.startswith("synthran"):
            return None
        return {
            "kind": "function",
            "defined_in": module,
            "signature": _signature(value),
        }
    if isinstance(
        value, (*SIMPLE_TYPES, Path, re.Pattern, tuple, list, set, frozenset, dict)
    ):
        return {"kind": "value", "value": _value(value)}
    return None


def _aliases() -> set[str]:
    """Former paths that are the same module object as their target."""

    record = yaml.safe_load(COMPATIBILITY.read_text(encoding="utf-8"))
    return set(record["aliases"])


def _exports() -> dict:
    private = referenced_private_names()
    result = {}
    aliases = _aliases()
    for module_name in non_frozen_modules():
        if module_name in aliases:
            continue
        module = importlib.import_module(module_name)
        # Names in __all__ count even when the module provides them lazily.
        names = (
            {name for name in vars(module) if not name.startswith("_")}
            | set(getattr(module, "__all__", ()))
            | set(private.get(module_name, []))
        )
        exported = {}
        for name in sorted(names):
            description = _describe(name, getattr(module, name))
            if description is not None:
                exported[name] = description
        result[module_name] = {
            "all": sorted(module.__all__) if hasattr(module, "__all__") else None,
            "names": exported,
        }
    return result


def _parser_tree(parser: argparse.ArgumentParser) -> dict:
    arguments = []
    subcommands = {}
    for action in parser._actions:
        if isinstance(action, argparse._HelpAction):
            continue
        if isinstance(action, argparse._SubParsersAction):
            subcommands = {
                "dest": action.dest,
                "required": action.required,
                "commands": {
                    name: _parser_tree(child) for name, child in action.choices.items()
                },
            }
            continue
        arguments.append(
            {
                "options": list(action.option_strings),
                "dest": action.dest,
                "action": type(action).__name__,
                "required": action.required,
                "default": _value(action.default),
                "type": getattr(action.type, "__name__", None),
                "choices": _value(list(action.choices)) if action.choices else None,
                "nargs": action.nargs,
                "const": _value(action.const),
            }
        )
    groups = [
        sorted(action.dest for action in group._group_actions)
        for group in parser._mutually_exclusive_groups
    ]
    return {
        "prog": parser.prog,
        "arguments": arguments,
        "mutually_exclusive": groups,
        "subcommands": subcommands,
    }


def _capture_parser(module_name: str) -> dict:
    module = importlib.import_module(module_name)
    entrypoint = getattr(module, CLI_ENTRYPOINTS[module_name])

    def capture(parser, *_args, **_kwargs):
        raise _Captured(parser)

    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("SYNTHRAN_", "R2LAB_", "POS_"))
    }
    with (
        mock.patch.object(argparse.ArgumentParser, "parse_known_args", capture),
        mock.patch.object(sys, "argv", [module_name]),
        mock.patch.dict(os.environ, environment, clear=True),
    ):
        try:
            entrypoint()
        except _Captured as captured:
            return _parser_tree(captured.parser)
    raise AssertionError(f"{module_name} did not parse arguments")


def _cli_trees() -> dict:
    return {name: _capture_parser(name) for name in sorted(CLI_ENTRYPOINTS)}


def _run_command(module: str, argv: list[str], directory: Path) -> dict:
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("SYNTHRAN_", "R2LAB_", "POS_"))
    }
    environment.update({"PYTHONPATH": str(ROOT), "COLUMNS": "200"})
    completed = subprocess.run(
        [sys.executable, "-m", module, *argv],
        cwd=directory,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    stderr = [line for line in completed.stderr.splitlines() if line.strip()]
    stdout = [line for line in completed.stdout.splitlines() if line.strip()]
    try:
        shape = _shape(json.loads(completed.stdout))
    except ValueError:
        shape = None
    return {
        "stdout_json": shape,
        "returncode": completed.returncode,
        "stdout_last": _normalize(stdout[-1]) if stdout else None,
        "stderr_last": _normalize(stderr[-1].replace(str(directory), "<cwd>"))
        if stderr
        else None,
        "traceback": "Traceback (most recent call last):" in completed.stderr,
    }


def _shape(value):
    if isinstance(value, dict):
        return {
            "keys": sorted(value),
            **{
                key: _shape(item)
                for key, item in value.items()
                if isinstance(item, (dict, list))
            },
        }
    if isinstance(value, list):
        return {"items": len(value), "first": _shape(value[0]) if value else None}
    return type(value).__name__


def _commands() -> dict:
    result = {}
    for module in sorted({*CLI_ENTRYPOINTS, *ARGUMENTLESS_ENTRYPOINTS}):
        cases = []
        argvs = [["--help"]] if module in CLI_ENTRYPOINTS else []
        planned = [(None, argv) for argv in [*argvs, *COMMAND_CASES.get(module, [])]]
        planned += PREPARED_CASES.get(module, [])
        for setup, argv in planned:
            with tempfile.TemporaryDirectory() as directory:
                cwd = Path(directory).resolve()
                if setup is not None:
                    setup(cwd)
                before = {path for path in cwd.rglob("*")}
                outcome = {"argv": argv, **_run_command(module, argv, cwd)}
                outcome["writes"] = sorted(
                    path.relative_to(cwd).as_posix()
                    for path in cwd.rglob("*")
                    if path not in before
                )
            if argv == ["--help"]:
                outcome = {
                    key: outcome[key]
                    for key in ("argv", "returncode", "traceback", "writes")
                }
            cases.append(outcome)
        result[module] = cases
    return result


def _literal_keys(node: ast.Dict) -> list[str] | None:
    keys = [
        key.value
        for key in node.keys
        if isinstance(key, ast.Constant) and isinstance(key.value, str)
    ]
    return sorted(keys) if keys and len(keys) == len(node.keys) else None


def _failure_records() -> dict:
    """Field names written by every function that produces a failure record."""

    result = {}
    for name in non_frozen_modules():
        tree = parse(module_files()[name])
        functions = [
            node
            for node in ast.walk(tree)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        ]
        for function in functions:
            strings = {
                node.value
                for node in ast.walk(function)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
            }
            if not _FAILURE_NAME.search(function.name) and not any(
                _FAILURE_MARKER.search(text) for text in strings
            ):
                continue
            literals = {
                tuple(keys)
                for node in ast.walk(function)
                if isinstance(node, ast.Dict) and (keys := _literal_keys(node))
            }
            assigned = {
                target.slice.value
                for node in ast.walk(function)
                if isinstance(node, ast.Assign)
                for target in node.targets
                if isinstance(target, ast.Subscript)
                and isinstance(target.slice, ast.Constant)
                and isinstance(target.slice.value, str)
            }
            key = f"{name}:{function.name}"
            while key in result:
                key += "+"
            result[key] = {
                "record_keys": [list(keys) for keys in sorted(literals)],
                "assigned_keys": sorted(assigned),
            }
    return result


def _matrix() -> dict:
    from synthran.qualification import github_matrix

    decisions = {row["id"]: row["expected"] for row in github_matrix()["include"]}
    return {
        "rows": len(decisions),
        "qualify": sorted(
            key for key, value in decisions.items() if value == "qualify"
        ),
        "reject": sorted(key for key, value in decisions.items() if value == "reject"),
    }


def _ssh() -> dict:
    from synthran.testbed import inventory
    from synthran.testbed.reservation import (
        r2lab,
        pos as reservation,
        release as reservation_release,
    )
    from synthran.qualification import baseline as software_baseline

    known = Path("/fixture/known_hosts")
    result = {
        "r2lab.ssh_options.faraday": r2lab.ssh_options("faraday.inria.fr", known),
        "r2lab.ssh_options.faraday_identity": r2lab.ssh_options(
            "faraday.inria.fr", known, "/fixture/id", connect_timeout=7
        ),
        "r2lab.ssh_options.other_gateway": r2lab.ssh_options("gateway.example", known),
        "inventory._ssh_common_args": inventory._ssh_common_args(known),
        "inventory._ssh_common_args.extra": inventory._ssh_common_args(
            known, " -o ServerAliveInterval=30 "
        ),
    }
    calls = []

    def completed(argv, *args, **kwargs):
        calls.append(list(argv))
        return subprocess.CompletedProcess(argv, 0, "", "")

    with (
        mock.patch.object(reservation, "run", side_effect=completed),
        contextlib.redirect_stdout(io.StringIO()),
    ):
        reservation._wait_for_ssh("sopnode-f1")
    with mock.patch("subprocess.run", side_effect=completed):
        software_baseline._ssh_jammy_ready("sopnode-f1")
        reservation_release._remote(
            host="faraday.inria.fr",
            username="user",
            identity_file="/fixture/id",
            known_hosts=known,
            argv=["rhubarbe", "leases"],
            stdin="",
        )
    result["reservation._wait_for_ssh"] = calls[0]
    result["software_baseline._ssh_jammy_ready"] = calls[1]
    result["reservation_release._remote"] = calls[2]
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("R2LAB_")
    }
    with mock.patch.dict(os.environ, environment, clear=True):
        rendered = inventory.render_inventory(
            {
                "platform": "r2lab",
                "nodes": {"core": "sopnode-f2", "ran": "sopnode-f3"},
                "host_vars": {
                    "sopnode-f2": {"ip": "10.0.0.2"},
                    "sopnode-f3": {"ip": "10.0.0.3"},
                },
                "r2lab_ssh": {"username": "slice", "identity_file": "/fixture/id"},
            },
            [{"device": "qhat01", "tunnel": {"mode": "mbim"}}],
            known,
            Path("/fixture/faraday_known_hosts"),
        )
    children = rendered["all"]["children"]
    result["inventory.render_inventory.sopnode"] = children["core_node"]["hosts"][
        "sopnode-f2"
    ]["ansible_ssh_common_args"]
    result["inventory.render_inventory.faraday"] = children["faraday"]["hosts"][
        "faraday.inria.fr"
    ]["ansible_ssh_common_args"]
    result["inventory.render_inventory.proxied_ue"] = children["qhats"]["hosts"][
        "qhat01"
    ]["ansible_ssh_common_args"]
    return result


def observe(*, commands: bool = True) -> dict:
    observed = {
        "exports": _exports(),
        "cli": _cli_trees(),
        "matrix": _matrix(),
        "ssh": _ssh(),
        "failure_records": _failure_records(),
    }
    if commands:
        observed["commands"] = _commands()
    return json.loads(json.dumps(observed))


class InterfaceContractTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.expected = json.loads(GOLDEN.read_text(encoding="utf-8"))

    def _compare(self, section: str, observed: dict) -> None:
        expected = self.expected[section]
        self.assertEqual(sorted(observed), sorted(expected), section)
        for key in expected:
            with self.subTest(section=section, key=key):
                self.assertEqual(observed[key], expected[key])

    def test_public_exports_and_signatures(self) -> None:
        self._compare("exports", json.loads(json.dumps(_exports())))

    def test_command_line_parsers(self) -> None:
        self._compare("cli", json.loads(json.dumps(_cli_trees())))

    def test_command_outcomes(self) -> None:
        self._compare("commands", json.loads(json.dumps(_commands())))

    def test_canonical_matrix_decisions(self) -> None:
        observed = _matrix()
        self.assertEqual(observed, self.expected["matrix"])
        self.assertEqual(
            (observed["rows"], len(observed["qualify"]), len(observed["reject"])),
            (27, 21, 6),
        )

    def test_failure_and_recovery_record_fields(self) -> None:
        self._compare("failure_records", json.loads(json.dumps(_failure_records())))

    def test_ssh_option_profiles(self) -> None:
        self._compare("ssh", json.loads(json.dumps(_ssh())))

    def test_golden_covers_every_command_module(self) -> None:
        self.assertEqual(
            sorted(self.expected["commands"]),
            sorted({*CLI_ENTRYPOINTS, *ARGUMENTLESS_ENTRYPOINTS}),
        )


if __name__ == "__main__":
    unittest.main()
