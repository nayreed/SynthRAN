"""Source conventions that keep artifacts independent of the controller locale."""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

from synthran.testbed.reservation import pos as reservation
from synthran.testbed import scenario
from tests.fixtures.source_analysis import (
    ROOT,
    module_files,
    non_frozen_modules,
    parse,
)

_TEXT_IO = {"read_text", "write_text"}


def _mode(node: ast.Call, name: str) -> ast.expr | None:
    if name == "fdopen" or isinstance(node.func, ast.Name):
        candidate = node.args[1] if len(node.args) > 1 else None
    else:
        candidate = node.args[0] if node.args else None
    for keyword in node.keywords:
        if keyword.arg == "mode":
            candidate = keyword.value
    return candidate


def locale_dependent_text_io(relative: str) -> list[str]:
    found = []
    for node in ast.walk(parse(relative)):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        if isinstance(function, ast.Attribute):
            name = function.attr
            if (
                name == "open"
                and isinstance(function.value, ast.Name)
                and function.value.id == "os"
            ):
                continue
        elif isinstance(function, ast.Name):
            name = function.id
        else:
            continue
        if any(keyword.arg in {"encoding", None} for keyword in node.keywords):
            continue
        if name in _TEXT_IO:
            found.append(f"{relative}:{node.lineno}: {name}() without encoding")
        elif name in {"open", "fdopen"}:
            mode = _mode(node, name)
            text = "r" if mode is None else getattr(mode, "value", None)
            if not isinstance(text, str):
                found.append(f"{relative}:{node.lineno}: {name}() with computed mode")
            elif "b" not in text:
                found.append(
                    f"{relative}:{node.lineno}: text {name}() without encoding"
                )
    return found


class SourceConventionTests(unittest.TestCase):
    def test_package_text_io_names_its_encoding(self) -> None:
        failures = []
        for name in non_frozen_modules():
            failures.extend(locale_dependent_text_io(module_files()[name]))
        self.assertEqual(failures, [])

    def test_guard_detects_locale_dependent_calls(self) -> None:
        source = textwrap.dedent(
            """
            from pathlib import Path
            import os
            Path("a").read_text()
            open("a", "w")
            Path("a").open()
            os.fdopen(3, "r")
            os.open("a", os.O_RDONLY)
            open("a", "rb")
            Path("a").write_text("x", encoding="utf-8")
            """
        )
        with tempfile.TemporaryDirectory() as directory:
            relative = Path(directory) / "sample.py"
            relative.write_text(source, encoding="utf-8")
            parse.cache_clear()
            try:
                found = locale_dependent_text_io(str(relative))
            finally:
                parse.cache_clear()
        self.assertEqual(len(found), 4, found)

    def test_reservation_modes_have_one_owner(self) -> None:
        self.assertIs(reservation.ACQUISITION_MODES, scenario.RESERVATION_MODES)
        self.assertIs(reservation.PROVIDER_MODES, scenario.PROVIDER_MODES)
        self.assertIs(scenario._RESERVATION_MODES, scenario.RESERVATION_MODES)
        self.assertIs(scenario._PROVIDER_MODES, scenario.PROVIDER_MODES)
        expected = {"create", "require-existing", "disabled"}
        self.assertEqual(set(scenario.RESERVATION_MODES), expected)
        self.assertEqual(set(scenario.PROVIDER_MODES), expected)

    def test_artifacts_round_trip_under_an_ascii_locale(self) -> None:
        program = textwrap.dedent(
            """
            import json, locale, sys
            from pathlib import Path
            from synthran.execution import runner
            from synthran.results.reconcile import _read as read_receipts
            directory = Path(sys.argv[1])
            assert locale.getpreferredencoding(False).lower() in {
                "ascii", "ansi_x3.4-1968", "us-ascii"
            }, locale.getpreferredencoding(False)
            source = directory / "source.json"
            source.write_bytes(
                json.dumps({"name": "caf\\u00e9 \\u00fc"}, ensure_ascii=False).encode()
            )
            lines = directory / "rows.jsonl"
            lines.write_bytes(source.read_bytes() + b"\\n")
            value = runner.read_json(source)
            rows = runner.read_jsonl(lines)
            receipts = read_receipts(lines)
            runner.write_json(directory / "copy.json", value)
            print(json.dumps([value, rows, receipts]))
            """
        )
        environment = {
            key: value
            for key, value in os.environ.items()
            if not key.startswith(("LC_", "LANG", "PYTHON"))
        }
        environment.update({"LC_ALL": "C", "PYTHONUTF8": "0", "PYTHONPATH": str(ROOT)})
        with tempfile.TemporaryDirectory() as directory:
            completed = subprocess.run(
                [sys.executable, "-c", program, directory],
                env=environment,
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            value = {"name": "café ü"}
            self.assertEqual(json.loads(completed.stdout), [value, [value], [value]])
            self.assertEqual(
                json.loads(Path(directory, "copy.json").read_text(encoding="utf-8")),
                value,
            )


if __name__ == "__main__":
    unittest.main()
