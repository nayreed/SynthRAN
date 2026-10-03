"""Removed symbols stay removed and documented."""

from __future__ import annotations

import importlib
import re
import unittest

import yaml

from tests.fixtures.source_analysis import ROOT, tracked_files

RECORD = ROOT / "docs/architecture/removed-symbols.yml"
# History and records that name removed symbols on purpose.
_RECORDS = (
    "docs/roadmap/",
    "docs/architecture/",
    "tests/fixtures/goldens/",
    "tests/test_removed_symbols.py",
)
_TEXT_SUFFIXES = {".py", ".sh", ".yml", ".yaml", ".md", ".toml", ".json", ".cfg", ".j2"}


class RemovedSymbolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.entries = yaml.safe_load(RECORD.read_text(encoding="utf-8"))["removed"]

    def test_every_removal_is_justified(self) -> None:
        self.assertTrue(self.entries)
        for entry in self.entries:
            for key in ("symbol", "reason", "replacement", "caller_proof"):
                self.assertTrue(entry.get(key), (entry.get("symbol"), key))

    def test_removed_symbols_are_absent_from_their_modules(self) -> None:
        for entry in self.entries:
            module, _, name = entry["symbol"].rpartition(".")
            with self.subTest(symbol=entry["symbol"]):
                self.assertFalse(hasattr(importlib.import_module(module), name))

    def test_active_sources_do_not_refer_to_removed_symbols(self) -> None:
        names = {entry["symbol"].rpartition(".")[2] for entry in self.entries}
        pattern = re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b")
        found = []
        for relative in tracked_files("."):
            if relative.startswith(_RECORDS):
                continue
            if not relative.endswith(tuple(_TEXT_SUFFIXES)):
                continue
            text = (ROOT / relative).read_text(encoding="utf-8")
            for match in pattern.finditer(text):
                line = text.count("\n", 0, match.start()) + 1
                found.append(f"{relative}:{line}: {match.group(0)}")
        self.assertEqual(found, [])


if __name__ == "__main__":
    unittest.main()
