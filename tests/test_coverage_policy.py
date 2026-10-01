"""Coverage baseline and ratchet policy contracts."""

from __future__ import annotations

import json
from pathlib import Path
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
POLICY = ROOT / "docs/ci/coverage-baseline.json"


class CoveragePolicyTests(unittest.TestCase):
    def test_pyproject_threshold_matches_measured_policy(self) -> None:
        policy = json.loads(POLICY.read_text(encoding="utf-8"))
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        report = project["tool"]["coverage"]["report"]

        self.assertEqual(report["precision"], policy["policy"]["precision"])
        self.assertEqual(report["fail_under"], policy["policy"]["minimum_percent"])
        self.assertLessEqual(
            policy["policy"]["minimum_percent"],
            policy["totals"]["percent_covered"],
        )
        self.assertEqual(policy["policy"]["rule"], "non-decreasing-ratchet")
        self.assertEqual(policy["authority"], "python-3.11")


if __name__ == "__main__":
    unittest.main()
