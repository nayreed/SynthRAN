from __future__ import annotations

import ast
import re
import tomllib
import unittest

import yaml
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FULL_SOURCE_CI = "python -m nox -s quality tests contracts deployment package"
EXPECTED_CI_DEPENDENCIES = {
    "pytest": "9.1.1",
    "pytest-cov": "7.1.0",
    "nox": "2026.8.17",
    "build": "1.6.1",
    "twine": "7.0.0",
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
    "_contracts.yml": "contracts",
    "_deployment.yml": "deployment",
    "_package.yml": "package",
}
PYTHON_MATRIX = {
    "3.11": "tests",
    "3.12": "tests312",
    "3.13": "tests313",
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
        options = {}
        for node in tree.body:
            if not isinstance(node, ast.Assign) or len(node.targets) != 1:
                continue
            target = node.targets[0]
            if (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Attribute)
                and target.value.attr == "options"
                and isinstance(target.value.value, ast.Name)
                and target.value.value.id == "nox"
            ):
                options[target.attr] = ast.literal_eval(node.value)
        self.assertEqual(EXPECTED_SESSIONS, options.get("sessions"))
        self.assertTrue(options.get("stop_on_first_error"))

    def test_quality_stages_checks_from_cheap_to_heavy(self) -> None:
        source = (ROOT / "noxfile.py").read_text(encoding="utf-8")
        tree = ast.parse(source)
        quality_node = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "quality"
        )
        quality = ast.get_source_segment(source, quality_node)
        self.assertIsNotNone(quality)

        compile_at = quality.index('"compileall"')
        import_at = quality.index("from synthran.cli import parser")
        sanity_at = quality.index('"test_repository_sanity.py"')
        ruff_install_at = quality.index("session.install(*RUFF_DEPS)")
        ruff_at = quality.index('"ruff"', ruff_install_at)
        source_install_at = quality.index("session.install(*SOURCE_QUALITY_DEPS)")
        shellcheck_at = quality.index('"shellcheck"', source_install_at)
        ansible_install_at = quality.index("session.install(*ANSIBLE_QUALITY_DEPS)")
        ansible_lint_at = quality.index('"ansible-lint"', ansible_install_at)

        for cheap_at in (compile_at, import_at, sanity_at):
            self.assertLess(cheap_at, ruff_install_at)
        self.assertLess(ruff_install_at, ruff_at)
        self.assertLess(ruff_at, source_install_at)
        self.assertLess(source_install_at, shellcheck_at)
        self.assertLess(shellcheck_at, ansible_install_at)
        self.assertLess(ansible_install_at, ansible_lint_at)
        self.assertIn('"test_workflows.py"', quality)
        self.assertNotIn('".[model,deployment]"', quality)

        deployment_start = source.index("def deployment(")
        deployment_end = source.index(
            "\n\n@nox.session(python=PYTHON)\ndef package", deployment_start
        )
        deployment = source[deployment_start:deployment_end]
        self.assertNotIn("test_workflows.py", deployment)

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

        python_workflow = (ROOT / ".github/workflows/_python.yml").read_text(
            encoding="utf-8"
        )
        self.assertIn("fail-fast: false", python_workflow)
        for version, session in PYTHON_MATRIX.items():
            self.assertIn(
                f'"python-version":"{version}","nox-session":"{session}"',
                python_workflow,
            )
        self.assertIn("inputs.full", python_workflow)
        self.assertIn("name: coverage-python-3.11", python_workflow)
        self.assertIn("if: ${{ matrix.coverage }}", python_workflow)
        self.assertNotIn("nox -s deployment", python_workflow)
        # Pull requests run Python 3.11; main runs every supported version.
        self.assertIn("full: ${{ github.event_name != 'pull_request' }}", caller)

        deployment_workflow = (ROOT / ".github/workflows/_deployment.yml").read_text(
            encoding="utf-8"
        )
        # Every canonical row runs in one job through the deployment_rows
        # session, which holds the per-row checks.
        self.assertIn("python -m nox -s deployment_rows", deployment_workflow)
        self.assertIn("python -m nox -s deployment_sources", deployment_workflow)
        self.assertNotIn("matrix.id", deployment_workflow)
        for reference in (
            "ref: 499ad3d6b0c0c8879f49edcc174f306ee72a4ff4",
            "ref: e53601e5209425867413d45d3d01ed9a1b696de7",
            "ref: 8dfb9890d127734cdcd6eee9df8c5d09b1a8076a",
            "ref: 7925f939ea36a3c4c1df5525f3718ce8470f6b3f",
            "tests/deployment/fixtures/fetch_pinned_public_source.sh",
            "https://github.com/sopnode/oai5g-rru.git",
            "9d7f2df8e98527c1a3b05c6352b167e8e9ce7c19",
        ):
            self.assertIn(reference, deployment_workflow)
        noxfile = (ROOT / "noxfile.py").read_text(encoding="utf-8")
        rows_start = noxfile.index("def _source_row_commands(")
        rows = noxfile[rows_start : noxfile.index("def hosted_bootstrap(")]
        for contract in (
            '"--github-matrix"',
            '"--source-row"',
            "tests/deployment/test_source_qualification_matrix.py",
            "tests/deployment/test_ueransim_helm_render.py",
            "tests/deployment/test_ueransim_open5gs_render.py",
            "tests/deployment/test_oai_chart_render.py",
            "tests/deployment/test_5g_ansible_contract.py",
            "test_core_lifecycle_contract.py::test_open5gs_lifecycle",
            "test_core_lifecycle_contract.py::test_free5gc_lifecycle",
            "test_core_profile_render.py::test_free5gc_profile",
            "test_oai_n320_contract.py::test_helper",
            "tests/deployment/test_srsran_contract.py",
            "tests/deployment/test_srsran_rfsim_render.py",
            "tests/deployment/test_oai_rfsim_ue_contract.py",
            "test_selected_cleanup_yaml_is_parseable",
            "deployment/playbooks/network.yml",
            'row["needs_free5gc"]',
            'row["needs_srsran_chart"]',
            'row["needs_oai_helper"]',
            'row["expected"] == "qualify"',
        ):
            self.assertIn(contract, rows)

        self.assertIn("name: Required", caller)
        self.assertIn("if: ${{ always() }}", caller)
        jobs = set(yaml.safe_load(caller)["jobs"])
        self.assertEqual(
            jobs,
            {"quality", "python", "contracts", "deployment", "package", "required"},
        )

        workflow = yaml.safe_load(caller)
        self.assertIn("workflow_dispatch", workflow["on"])
        for job in ("contracts", "deployment", "package"):
            self.assertEqual(
                workflow["jobs"][job]["if"],
                "${{ github.event_name != 'pull_request' }}",
            )
        self.assertNotIn("if", workflow["jobs"]["python"])
        required = workflow["jobs"]["required"]["steps"][0]["run"]
        self.assertIn('if [[ "$EVENT" == "pull_request" ]]; then', required)
        self.assertIn("full_ok=skipped", required)

        for job in ("python", "contracts", "deployment", "package"):
            match = re.search(
                rf"(?ms)^  {job}:\n(?P<body>.*?)(?=^  [a-z0-9_-]+:|\Z)",
                caller,
            )
            self.assertIsNotNone(match, job)
            self.assertIn("needs: quality", match.group("body"), job)


if __name__ == "__main__":
    unittest.main()
