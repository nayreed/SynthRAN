"""Former module paths keep importing and running the code that moved."""

from __future__ import annotations

import ast
import builtins
import importlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import warnings

import yaml

from tests.fixtures.source_analysis import (
    ROOT,
    FROZEN_PREFIXES,
    imports_of,
    internal_target,
    module_files,
    parse,
)
from synthran.cli import DELEGATED
from tests.test_interface_contracts import PREPARED_CASES, _run_command
from tests.test_module_inventory import external_callers

RECORD = ROOT / "docs/architecture/compatibility.yml"
INVENTORY = ROOT / "docs/architecture/module-inventory.yml"
GOLDEN = ROOT / "tests/fixtures/goldens/interfaces.json"
BUILTINS = set(dir(builtins))


def _record() -> dict:
    return yaml.safe_load(RECORD.read_text(encoding="utf-8"))


def _guard(tree: ast.Module) -> ast.If | None:
    for node in tree.body:
        if (
            isinstance(node, ast.If)
            and isinstance(node.test, ast.Compare)
            and isinstance(node.test.left, ast.Name)
            and node.test.left.id == "__name__"
        ):
            return node
    return None


def _is_alias_assignment(node: ast.stmt) -> bool:
    return (
        isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and ast.unparse(node.targets[0]) == "sys.modules[__name__]"
        and ast.unparse(node.value) == "_target"
    )


def _deprecated(entry: dict) -> bool:
    """Aliases with no recorded reason to stay warn on import and when run."""
    return not entry.get("permanent") and not entry.get("callers")


def _warns(statement: ast.stmt, alias: str, target: str) -> bool:
    return ast.unparse(statement) == ast.unparse(
        ast.parse(
            f"warnings.warn({alias + ' is deprecated; import ' + target!r}, "
            "DeprecationWarning, stacklevel=2)"
        ).body[0]
    )


def _notice(alias: str, target: str) -> str:
    owners = {
        owner: f"synthran {area} {command}"
        for area, owned in DELEGATED.items()
        for command, (owner, _) in owned.items()
    }
    run = owners.get(target, f"python -m {target}")
    return f"python -m {alias} is deprecated; run {run}"


def _program(module: str) -> str:
    return Path(module_files()[module]).name


class CompatibilityPathTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.record = _record()
        cls.aliases = cls.record["aliases"]
        cls.inventory = yaml.safe_load(INVENTORY.read_text(encoding="utf-8"))

    def test_record_matches_the_compatibility_layer(self) -> None:
        recorded = set(self.aliases) | set(self.record["entrypoints"])
        layer = {
            name
            for name, entry in self.inventory["modules"].items()
            if entry["layer"] == "compatibility"
        }
        self.assertEqual(sorted(layer), sorted(recorded))
        for name, entry in self.aliases.items():
            self.assertIn(entry["target"], module_files(), name)
            self.assertNotEqual(
                self.inventory["modules"][entry["target"]]["layer"],
                "compatibility",
                name,
            )
            if entry.get("permanent") or entry.get("callers"):
                self.assertTrue(entry.get("reason"), name)

    def test_aliases_hold_nothing_but_their_target(self) -> None:
        for name, entry in self.aliases.items():
            with self.subTest(alias=name):
                tree = parse(module_files()[name])
                body = list(tree.body)
                self.assertIsInstance(body.pop(0), ast.Expr)
                self.assertEqual(ast.unparse(body.pop(0)), "import sys")
                deprecated = _deprecated(entry)
                if deprecated:
                    self.assertEqual(ast.unparse(body.pop(0)), "import warnings")
                parent, leaf = entry["target"].rsplit(".", 1)
                self.assertEqual(
                    ast.unparse(body.pop(0)), f"from {parent} import {leaf} as _target"
                )
                guard = _guard(tree)
                if guard is None:
                    if deprecated:
                        self.assertTrue(_warns(body.pop(0), name, entry["target"]))
                    self.assertEqual(len(body), 1)
                    self.assertTrue(_is_alias_assignment(body[0]))
                    continue
                self.assertEqual(body, [guard])
                orelse = list(guard.orelse)
                if deprecated:
                    self.assertTrue(_warns(orelse.pop(0), name, entry["target"]))
                    notice = guard.body[0]
                    self.assertEqual(
                        ast.unparse(notice),
                        f"print({_notice(name, entry['target'])!r}, file=sys.stderr)",
                    )
                self.assertEqual(len(orelse), 1)
                self.assertTrue(_is_alias_assignment(orelse[0]))
                names = {
                    node.id
                    for statement in guard.body
                    for node in ast.walk(statement)
                    if isinstance(node, ast.Name)
                }
                self.assertLessEqual(names - BUILTINS, {"_target", "sys"})
                self.assertEqual(
                    {
                        internal_target(edge.target)
                        for edge in imports_of(name)
                        if internal_target(edge.target)
                    },
                    {entry["target"]},
                )

    def test_former_path_is_the_target_module_object(self) -> None:
        for name, entry in self.aliases.items():
            with self.subTest(alias=name), warnings.catch_warnings():
                # test_only_deprecated_aliases_warn_on_import checks the warning.
                warnings.simplefilter("ignore", DeprecationWarning)
                former = importlib.import_module(name)
                target = importlib.import_module(entry["target"])
                self.assertIs(former, target)
                parent, leaf = name.rsplit(".", 1)
                self.assertIs(getattr(importlib.import_module(parent), leaf), target)

    def test_only_deprecated_aliases_warn_on_import(self) -> None:
        probe = (
            "import importlib, json, sys, warnings\n"
            "found = {}\n"
            "for name in sys.argv[1:]:\n"
            "    with warnings.catch_warnings(record=True) as caught:\n"
            "        warnings.simplefilter('always')\n"
            "        importlib.import_module(name)\n"
            "    found[name] = [str(w.message) for w in caught\n"
            "                   if w.category is DeprecationWarning]\n"
            "print(json.dumps(found))\n"
        )
        completed = subprocess.run(
            [sys.executable, "-c", probe, *sorted(self.aliases)],
            capture_output=True,
            text=True,
            cwd=ROOT,
            check=True,
        )
        expected = {
            name: [f"{name} is deprecated; import {entry['target']}"]
            if _deprecated(entry)
            else []
            for name, entry in self.aliases.items()
        }
        self.assertEqual(json.loads(completed.stdout), expected)

    def test_packages_keep_the_former_module_names(self) -> None:
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["exports"]
        for name, entry in self.record["packages"].items():
            package = importlib.import_module(name)
            self.assertTrue(module_files()[name].endswith("/__init__.py"), name)
            recorded = entry["exports"]
            self.assertLessEqual(set(recorded), set(golden[name]["names"]), name)
            for attribute, owner in recorded.items():
                with self.subTest(package=name, name=attribute):
                    self.assertIs(
                        getattr(package, attribute),
                        getattr(importlib.import_module(owner), attribute),
                    )

    def test_former_entrypoints_match_the_target_golden(self) -> None:
        golden = json.loads(GOLDEN.read_text(encoding="utf-8"))["commands"]
        for name, entry in sorted(self.aliases.items()):
            if _guard(parse(module_files()[name])) is None:
                continue
            target = entry["target"]
            setups = {
                tuple(argv): setup for setup, argv in PREPARED_CASES.get(target, [])
            }
            programs = (_program(name), _program(target))
            for expected in golden[target]:
                argv = expected["argv"]
                with self.subTest(alias=name, argv=argv):
                    with tempfile.TemporaryDirectory() as directory:
                        cwd = Path(directory).resolve()
                        setup = setups.get(tuple(argv))
                        if setup is not None:
                            setup(cwd)
                        before = set(cwd.rglob("*"))
                        observed = {"argv": argv, **_run_command(name, argv, cwd)}
                        if _deprecated(entry):
                            notice = _notice(name, target)
                            # The notice is the first stderr line; nothing else
                            # changes, so a command silent on stderr ends with it.
                            if observed.get("stderr_last") == notice:
                                observed["stderr_last"] = None
                        observed["writes"] = sorted(
                            path.relative_to(cwd).as_posix()
                            for path in cwd.rglob("*")
                            if path not in before
                        )
                    observed = {key: observed[key] for key in expected}
                    for key in ("stdout_last", "stderr_last"):
                        for value in (observed, expected):
                            if isinstance(value.get(key), str):
                                for program in programs:
                                    value[key] = value[key].replace(program, "<prog>")
                    self.assertEqual(observed, expected)

    def test_package_code_never_imports_an_alias(self) -> None:
        aliases = set(self.aliases)
        found = set()
        for source, path in module_files().items():
            if source in aliases:
                continue
            for edge in imports_of(source):
                target = internal_target(edge.target)
                if target in aliases:
                    found.add((source, target))
        frozen = {
            (source, target)
            for source, target in found
            if module_files()[source].startswith(FROZEN_PREFIXES)
        }
        self.assertEqual(found - frozen, set())
        for _source, target in frozen:
            self.assertTrue(self.aliases[target].get("permanent"), target)

    def test_only_recorded_callers_use_a_former_path(self) -> None:
        callers = external_callers()
        for name, entry in self.aliases.items():
            with self.subTest(alias=name):
                self.assertEqual(callers.get(name, []), entry.get("callers", []))


if __name__ == "__main__":
    unittest.main()
