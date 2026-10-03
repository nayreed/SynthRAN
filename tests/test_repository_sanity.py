"""Deterministic repository presentation and layout invariants."""

from __future__ import annotations

from pathlib import Path
import re
import tomllib
import unittest
from urllib.parse import quote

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

    def test_readme_badges_are_private_repository_safe(self) -> None:
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
            "project"
        ]

        for forbidden in (
            "img.shields.io/badge/dynamic/",
            "img.shields.io/github/",
            "raw.githubusercontent.com",
        ):
            self.assertNotIn(
                forbidden,
                readme,
                f"README badge requires unauthenticated private-repository access: {forbidden}",
            )

        requires_python = quote(project["requires-python"], safe="")
        version = quote(project["version"], safe="")
        self.assertIn(
            f"https://img.shields.io/badge/Python-{requires_python}-3776AB",
            readme,
            "Python badge must match project.requires-python",
        )
        self.assertIn(
            f"https://img.shields.io/badge/version-{version}-7C3AED",
            readme,
            "version badge must match project.version",
        )
        self.assertIn(
            "https://img.shields.io/badge/CI-GitHub_Actions-2088FF",
            readme,
            "CI badge must remain a private-repository-safe navigation badge",
        )


if __name__ == "__main__":
    unittest.main()
