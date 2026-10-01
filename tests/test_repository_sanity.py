"""Deterministic repository presentation and layout invariants."""

from __future__ import annotations

from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]


class RepositorySanityTests(unittest.TestCase):
    def test_duplicate_scenario_catalog_is_absent(self) -> None:
        self.assertFalse(
            (ROOT / "scenarios").exists(),
            "the duplicated top-level scenarios/ catalog must not be reintroduced",
        )

    def test_readme_does_not_reference_removed_presentation_artwork(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIsNone(
            re.search(r"readme-(?:hero|architecture).*\.svg", readme),
            "README references removed presentation artwork",
        )


if __name__ == "__main__":
    unittest.main()
