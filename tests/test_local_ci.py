from __future__ import annotations

import ast
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FULL_SOURCE_CI = "python -m nox -s quality tests contracts deployment package"
EXPECTED_CI_DEPENDENCIES = {
    "pytest": "9.1.1",
    "pytest-cov": "7.1.0",
    "nox": "2026.8.17",
    "build": "1.6.1",
    "ruff": "0.16.9",
    "shellcheck-py": "0.11.0.1",
    "yamllint": "1.38.0",
    "ansible-lint": "26.9.0",
    "actionlint-py": "1.7.12.25",
    "pyflakes": "4.0.1",
    "mypy": "2.3.1",
}
EXPECTED_SESSIONS = ["quality", "tests", "contracts", "deployment", "package"]
REUSABLE_SESSIONS = {
    "_quality.yml": "quality",
    "_python.yml": "tests",
    "_contracts.yml": "contracts",
    "_deployment.yml": "deployment",
    "_package.yml": "package",
}


class LocalCIRunnerTests(unittest.TestCase):
    def test_ci_tool_versions_are_exactly_pinned(self) -> None:
        data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        dependencies = data["project"]["optional-dependencies"]["ci"]
        parsed = {}
        for dependency in dependencies:
            self.assertIn("==", dependency, dependency)
            name, version = dependency.split("==", 1)
            parsed[name] = version
        self.assertEqual(EXPECTED_CI_DEPENDENCIES, parsed)

    def test_nox_default_sessions_are_the_required_source_ci_surface(self) -> None:
        tree = ast.parse((ROOT / "noxfile.py").read_text(encoding="utf-8"))
        sessions = None
        for node in tree.body:
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            if (
                isinstance(target, ast.Attribute)
                and target.attr == "sessions"
                and isinstance(target.value, ast.Attribute)
                and target.value.attr == "options"
                and isinstance(target.value.value, ast.Name)
                and target.value.value.id == "nox"
            ):
                sessions = ast.literal_eval(node.value)
                break
        self.assertEqual(EXPECTED_SESSIONS, sessions)

    def test_documentation_exposes_the_same_full_source_ci_command(self) -> None:
        text = (ROOT / "docs/ci/local-ci.md").read_text(encoding="utf-8")
        self.assertIn(FULL_SOURCE_CI, text)

    def test_github_ci_calls_the_same_nox_sessions_through_reusable_workflows(
        self,
    ) -> None:
        caller = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
        for workflow, session in REUSABLE_SESSIONS.items():
            self.assertIn(f"uses: ./.github/workflows/{workflow}", caller)
            reusable = (ROOT / ".github/workflows" / workflow).read_text(
                encoding="utf-8"
            )
            self.assertIn(f"python -m nox -s {session}", reusable)

        self.assertIn("name: Required", caller)
        self.assertIn("if: ${{ always() }}", caller)
        self.assertIn("name: Repository checks", caller)

        legacy = (ROOT / ".github/workflows/legacy-ci.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn(FULL_SOURCE_CI, legacy)


if __name__ == "__main__":
    unittest.main()
