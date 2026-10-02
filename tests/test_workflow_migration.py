"""Require explicit ownership and same-commit proof before workflow retirement."""

import ast
import hashlib
from pathlib import Path
import re
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]


class WorkflowMigrationTests(unittest.TestCase):
    def test_every_legacy_workflow_has_executable_replacement_owners(self):
        baseline = yaml.safe_load((ROOT / "docs/ci/baseline-inventory.yml").read_text())
        expected = {
            entry["path"]
            for entry in baseline["entries"]
            if entry["path"].startswith(".github/workflows/")
        }
        expected -= {".github/workflows/ci.yml", ".github/workflows/codeql.yml"}
        expected.add(".github/workflows/legacy-ci.yml")
        migration = yaml.safe_load(
            (ROOT / "docs/ci/workflow-migration.yml").read_text()
        )
        self.assertEqual({row["path"] for row in migration["workflows"]}, expected)
        self.assertEqual(len(migration["workflows"]), len(expected))
        sessions = {
            node.name
            for node in ast.parse((ROOT / "noxfile.py").read_text()).body
            if isinstance(node, ast.FunctionDef)
        }
        for row in migration["workflows"]:
            self.assertTrue((ROOT / row["replacement_workflow"]).is_file())
            self.assertTrue(row["owners"])
            for owner in row["owners"]:
                self.assertTrue((ROOT / owner).is_file(), owner)
            self.assertTrue(set(row["sessions"]) <= sessions)
            self.assertTrue(row["steps"])
            path = ROOT / row["path"]
            if row["retired"]:
                self.assertFalse(path.exists())
                evidence = migration["equivalence"]
                self.assertRegex(evidence["source_sha"], r"^[0-9a-f]{40}$")
                runs = {run["name"]: run for run in evidence["runs"]}
                for name in (row["name"], "CI", "CodeQL"):
                    self.assertEqual(runs[name]["conclusion"], "success")
                    self.assertRegex(
                        runs[name]["url"],
                        r"^https://github.com/nayreed/SynthRAN/actions/runs/[0-9]+$",
                    )
                for name in (
                    "Deployment / External source contracts",
                    "Deployment / Disposable host bootstrap",
                ):
                    self.assertIn(name, evidence["successful_replacement_jobs"])
            else:
                self.assertEqual(
                    hashlib.sha256(path.read_bytes()).hexdigest(),
                    row["baseline_file_sha256"],
                )

    def test_reusable_execution_preserves_hosted_and_external_boundaries(self):
        workflow = yaml.safe_load(
            (ROOT / ".github/workflows/_deployment.yml").read_text()
        )
        for job, session in (
            ("sources", "deployment_sources"),
            ("hosted_bootstrap", "hosted_bootstrap"),
        ):
            definition = workflow["jobs"][job]
            self.assertEqual(definition["runs-on"], "ubuntu-latest")
            self.assertTrue(
                any(
                    step.get("run") == f"python -m nox -s {session}"
                    for step in definition["steps"]
                )
            )
        caller = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
        self.assertIn("deployment", caller["jobs"]["required"]["needs"])
        nox = (ROOT / "noxfile.py").read_text()
        self.assertIn('"--run-hosted-bootstrap"', nox)
        self.assertIn('"--resolve-chart-images"', nox)
        self.assertIn('"--require-deployment-inputs"', nox)
        self.assertNotIn(
            "hosted_bootstrap", re.search(r"nox.options.sessions = (.*)", nox)[1]
        )
