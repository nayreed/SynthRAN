"""Prevent silent loss of source checks during CI migration."""

from collections import Counter
from pathlib import Path
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class MigrationInventoryTests(unittest.TestCase):
    def setUp(self):
        self.inventory = yaml.safe_load(
            (ROOT / "docs/ci/check-migration.yml").read_text()
        )
        self.entries = self.inventory["entries"]

    def test_every_current_test_checker_and_workflow_has_one_owner(self):
        expected = {
            str(path.relative_to(ROOT))
            for directory, pattern in (
                ("tests", "test_*.py"),
                ("tools", "check_*.py"),
                ("tools", "validate_*.py"),
                (".github/workflows", "*.yml"),
            )
            for path in (ROOT / directory).rglob(pattern)
        }
        actual = [entry["path"] for entry in self.entries]
        self.assertEqual(len(actual), len(set(actual)))
        self.assertEqual(set(actual), expected)
        for entry in self.entries:
            for key in (
                "category",
                "owner",
                "destination",
                "disposition",
                "execution_layer",
            ):
                self.assertTrue(entry[key], (entry["path"], key))
            if entry["path"].startswith("tools/check_"):
                self.assertTrue(entry["destination"].startswith("tests/"), entry)

    def test_category_totals_and_absent_live_layers_are_explicit(self):
        actual = Counter(entry["category"] for entry in self.entries)
        for category, count in self.inventory["category_counts"].items():
            self.assertEqual(actual[category], count)
        self.assertEqual(set(actual) - set(self.inventory["category_counts"]), set())
        for category in ("controller-only-preflight", "sop-integration", "r2lab-hil"):
            self.assertEqual(actual[category], 0)
            self.assertTrue(self.inventory["absent_layers"][category])

    def test_original_baseline_checks_cannot_disappear_from_accounting(self):
        baseline = yaml.safe_load((ROOT / self.inventory["baseline"]).read_text())
        self.assertEqual(
            baseline["starting_sha"], "3ebacd05974397e9657b7b1d03c8070985e62916"
        )
        self.assertEqual(len(baseline["entries"]), 67)
        self.assertTrue(
            {entry["path"] for entry in baseline["entries"]}
            <= {entry["path"] for entry in self.entries}
        )
        # Artifact-only validation must not be relabelled as live execution.
        artifact = next(
            entry
            for entry in self.entries
            if entry["path"] == "tools/validate_issue124_physical.py"
        )
        self.assertEqual(artifact["category"], "retained-live-artifact-validator")
        self.assertEqual(artifact["execution_layer"], "artifact-only")


if __name__ == "__main__":
    unittest.main()
