"""Prevent silent loss of source checks during CI migration."""

from collections import Counter
from pathlib import Path
import re
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class MigrationInventoryTests(unittest.TestCase):
    def setUp(self):
        self.inventory = yaml.safe_load(
            (ROOT / "docs/ci/check-migration.yml").read_text()
        )
        self.entries = self.inventory["entries"]
        self.active_entries = [
            entry for entry in self.entries if entry.get("active", True)
        ]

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
        all_paths = [entry["path"] for entry in self.entries]
        active_paths = [entry["path"] for entry in self.active_entries]
        self.assertEqual(len(all_paths), len(set(all_paths)))
        self.assertEqual(set(active_paths), expected)
        for entry in self.active_entries:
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

    def test_external_github_actions_are_pinned_to_full_commits(self):
        action_line = re.compile(r"^\s*(?:-\s*)?uses:\s*(\S+)(?:\s+#\s*(.+))?$")
        immutable = re.compile(r"^[^@\s]+@[0-9a-f]{40}$")
        checked = 0
        for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
            for line_number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), start=1
            ):
                match = action_line.match(line)
                if match is None:
                    continue
                checked += 1
                target, version_comment = match.groups()
                if target.startswith("./"):
                    continue
                self.assertRegex(
                    target,
                    immutable,
                    f"{path.relative_to(ROOT)}:{line_number}: external action is not pinned",
                )
                self.assertTrue(
                    version_comment,
                    f"{path.relative_to(ROOT)}:{line_number}: pinned action needs a version comment",
                )

        self.assertGreater(checked, 0, "action pin scan must inspect uses entries")

    def test_category_totals_and_absent_live_layers_are_explicit(self):
        actual = Counter(entry["category"] for entry in self.active_entries)
        for category, count in self.inventory["category_counts"].items():
            self.assertEqual(actual[category], count)
        self.assertEqual(set(actual) - set(self.inventory["category_counts"]), set())
        self.assertEqual(actual["controller-only-preflight"], 2)
        self.assertFalse(self.inventory["absent_layers"]["controller-only-preflight"])
        self.assertEqual(actual["sop-integration"], 1)
        self.assertFalse(self.inventory["absent_layers"]["sop-integration"])
        self.assertEqual(actual["r2lab-hil"], 1)
        self.assertFalse(self.inventory["absent_layers"]["r2lab-hil"])

    def test_inactive_entries_are_auditable_history(self):
        for entry in self.entries:
            if entry.get("active", True):
                continue
            self.assertFalse((ROOT / entry["path"]).exists(), entry["path"])
            self.assertIn(
                entry["disposition"],
                {"migrated", "removed-after-equivalence"},
                entry["path"],
            )
            self.assertRegex(
                entry.get("equivalence_sha", ""),
                r"^[0-9a-f]{40}$",
                entry["path"],
            )
            self.assertTrue(entry["destination"], entry["path"])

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
            for entry in self.active_entries
            if entry["path"] == "tools/validate_physical_evidence.py"
        )
        self.assertEqual(artifact["category"], "retained-live-artifact-validator")
        self.assertEqual(artifact["execution_layer"], "artifact-only")
        physical = next(
            entry
            for entry in self.active_entries
            if entry["path"] == "tools/validate_physical_qualification.py"
        )
        self.assertEqual(physical["category"], "retained-live-artifact-validator")
        self.assertEqual(physical["execution_layer"], "artifact-only")


if __name__ == "__main__":
    unittest.main()
