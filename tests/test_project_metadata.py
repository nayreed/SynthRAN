"""Dependency-free project metadata contract for the earliest CI boundary."""

from __future__ import annotations

from pathlib import Path
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ProjectMetadataTests(unittest.TestCase):
    def test_project_metadata_is_well_formed(self) -> None:
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
            "project"
        ]
        self.assertEqual(project["name"], "synthran")
        self.assertTrue(project["version"])
        self.assertTrue(project["requires-python"])


if __name__ == "__main__":
    unittest.main()
