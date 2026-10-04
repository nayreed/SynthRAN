"""Require explicit ownership and same-commit proof before workflow retirement."""

import ast
import hashlib
from pathlib import Path
import re
import unittest

import yaml

ROOT = Path(__file__).resolve().parents[1]
# The one expression that may move CI onto the self-hosted Duckburg runner:
# only when the repository variable asks for it, and never for a fork PR.
CI_RUNNER_SWITCH = (
    "vars.SYNTHRAN_CI_RUNNER == 'duckburg' && (github.event_name != 'pull_request' "
    "|| github.event.pull_request.head.repo.full_name == github.repository) "
    '&& \'["self-hosted","linux","x64","duckburg-controller"]\' '
    "|| '\"ubuntu-24.04\"'"
)
CI_RUNNER_SWITCH_JOBS = {("ci.yml", "required"), ("_qualification.yml", "authorize")}
CI_RUNNER_INPUT_WORKFLOWS = {
    "_quality.yml",
    "_python.yml",
    "_contracts.yml",
    "_deployment.yml",
    "_package.yml",
}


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
                self.assertEqual(len(runs), len(evidence["runs"]))
                self.assertEqual(
                    set(runs),
                    {item["name"] for item in migration["workflows"]}
                    | {"CI", "CodeQL"},
                )
                for name in (row["name"], "CI", "CodeQL"):
                    self.assertEqual(runs[name]["conclusion"], "success")
                    self.assertEqual(runs[name]["head_sha"], evidence["source_sha"])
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

    def test_consolidated_workflows_keep_logic_in_versioned_owners(self):
        migration = yaml.safe_load(
            (ROOT / "docs/ci/workflow-migration.yml").read_text()
        )
        expected = {
            "ci.yml",
            "codeql.yml",
            "_quality.yml",
            "_python.yml",
            "_contracts.yml",
            "_deployment.yml",
            "_package.yml",
            "_qualification.yml",
            "controller-qualification.yml",
            "hil-r2lab.yml",
            "integration-rfsim.yml",
        }
        workflows = ROOT / ".github/workflows"
        if all(row["retired"] for row in migration["workflows"]):
            self.assertEqual({path.name for path in workflows.glob("*.yml")}, expected)
        self.assertFalse((ROOT / ".ansible-lint-ignore").exists())
        for name in expected:
            workflow = yaml.safe_load((workflows / name).read_text())
            self.assertNotIn("ubuntu-latest", (workflows / name).read_text())
            for job_name, job in workflow["jobs"].items():
                if "runs-on" in job:
                    expected_runner = "ubuntu-24.04"
                    if (name, job_name) == ("_qualification.yml", "qualify"):
                        expected_runner = [
                            "self-hosted",
                            "linux",
                            "x64",
                            "duckburg-controller",
                        ]
                    elif (name, job_name) in CI_RUNNER_SWITCH_JOBS:
                        expected_runner = "${{ fromJSON(" + CI_RUNNER_SWITCH + ") }}"
                    elif name in CI_RUNNER_INPUT_WORKFLOWS and (
                        (name, job_name) != ("_deployment.yml", "hosted_bootstrap")
                    ):
                        expected_runner = "${{ fromJSON(inputs.runner) }}"
                    self.assertEqual(
                        job["runs-on"], expected_runner, (name, job.get("name"))
                    )
                for label in [
                    job.get("name", ""),
                    *[step.get("name", "") for step in job.get("steps", [])],
                ]:
                    self.assertNotRegex(label, r"(?i)\b(?:issue|sub|gate)\s*#?\s*\d+")
                for step in job.get("steps", []):
                    command = step.get("run", "")
                    self.assertNotIn("<<", command, (name, step.get("name")))
                    self.assertNotRegex(command, r"python(?:3)?\s+-c\b")

    def _qualification_command(self, step_name):
        workflow = yaml.safe_load(
            (ROOT / ".github/workflows/_qualification.yml").read_text()
        )
        return next(
            step["run"]
            for step in workflow["jobs"]["qualify"]["steps"]
            if step.get("name") == step_name
        )

    def test_protected_rfsim_workflow_is_manual_serialized_and_canonical(self):
        path = ROOT / ".github/workflows/integration-rfsim.yml"
        workflow = yaml.safe_load(path.read_text())
        self.assertEqual(set(workflow["on"]), {"workflow_dispatch"})
        self.assertEqual(
            workflow["concurrency"],
            {"group": "integration-rfsim", "cancel-in-progress": False},
        )
        inputs = workflow["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(inputs["mode"]["options"], ["qualification", "debug"])
        self.assertTrue(inputs["target_sha"]["required"])
        self.assertTrue(inputs["minimum_remaining_minutes"]["required"])
        caller = workflow["jobs"]["qualify"]
        self.assertEqual(caller["uses"], "./.github/workflows/_qualification.yml")
        self.assertEqual(caller["with"]["layer"], "software")
        for name in ("mode", "row_id", "minimum_remaining_minutes"):
            self.assertEqual(caller["with"][name], f"${{{{ inputs.{name} }}}}")
        self.assertNotIn("radio_unit", caller["with"])
        command = self._qualification_command(
            "Start canonical protected software campaign"
        )
        self.assertIn("-m synthran.software_campaign", command)
        self.assertIn("--stage start", command)
        self.assertNotIn("--no-reservation", command)
        self.assertIn("--minimum-remaining-minutes", command)
        self.assertIn("--row-id", command)

    def test_qualification_needs_full_ci_and_codeql_scans_main(self):
        workflow = yaml.safe_load(
            (ROOT / ".github/workflows/_qualification.yml").read_text()
        )
        authorize = next(
            step["run"]
            for step in workflow["jobs"]["authorize"]["steps"]
            if step.get("id") == "authorize"
        )
        # Pull-request CI runs Python 3.11 only, so it can authorize a debug
        # run but never qualification evidence.
        self.assertIn('if [[ "${MODE}" == "qualification" ]]; then', authorize)
        self.assertIn('ci_events=\'["push", "workflow_dispatch"]\'', authorize)
        self.assertIn(
            'ci_events=\'["push", "workflow_dispatch", "pull_request"]\'',
            authorize,
        )
        self.assertIn("select(.event as $event | $events | index($event))", authorize)
        codeql = yaml.safe_load((ROOT / ".github/workflows/codeql.yml").read_text())
        self.assertEqual(set(codeql["on"]), {"push", "schedule"})
        self.assertEqual(codeql["on"]["push"]["branches"], ["main"])

    def test_rfsim_campaign_runs_each_canonical_row_as_its_own_step(self):
        from synthran.qualification.policy.software import software_rows

        steps = yaml.safe_load(
            (ROOT / ".github/workflows/_qualification.yml").read_text()
        )["jobs"]["qualify"]["steps"]
        names = [step.get("name", "") for step in steps]
        rows = [row["id"] for row in software_rows("qualification")]
        start = names.index("Start canonical protected software campaign")
        finish = names.index("Finish canonical protected software campaign")
        row_steps = steps[start + 1 : finish]
        self.assertEqual(
            [step["name"] for step in row_steps],
            [f"RFSIM row {index}/9: {row}" for index, row in enumerate(rows, 1)],
        )
        started = "steps.software-start.outcome == 'success'"
        self.assertEqual(steps[start]["id"], "software-start")
        for row, step in zip(rows, row_steps):
            # Every row runs after an earlier failure, but not after a cancel,
            # and debug mode runs only the selected row.
            condition = step["if"]
            self.assertIn("!cancelled()", condition)
            self.assertIn(started, condition)
            self.assertIn(
                f"(inputs.mode == 'qualification' || inputs.row_id == '{row}')",
                condition,
            )
            self.assertIn("--stage row", step["run"])
            self.assertRegex(step["run"], rf"--row-id {row}\s")
        finish_step = steps[finish]
        self.assertIn("!cancelled()", finish_step["if"])
        self.assertIn(started, finish_step["if"])
        self.assertIn("--stage finish", finish_step["run"])

    def test_physical_hil_workflow_is_manual_serialized_and_non_acquiring(self):
        path = ROOT / ".github/workflows/hil-r2lab.yml"
        workflow = yaml.safe_load(path.read_text())
        self.assertEqual(set(workflow["on"]), {"workflow_dispatch"})
        self.assertEqual(
            workflow["concurrency"],
            {"group": "hil-r2lab", "cancel-in-progress": False},
        )
        inputs = workflow["on"]["workflow_dispatch"]["inputs"]
        self.assertEqual(inputs["radio_unit"]["options"], ["n300", "n320"])
        self.assertEqual(inputs["mode"]["options"], ["qualification", "debug"])
        self.assertTrue(inputs["target_sha"]["required"])
        self.assertTrue(inputs["minimum_remaining_minutes"]["required"])
        caller = workflow["jobs"]["qualify"]
        self.assertEqual(caller["uses"], "./.github/workflows/_qualification.yml")
        self.assertEqual(caller["with"]["layer"], "physical")
        for name in ("radio_unit", "mode", "row_id", "minimum_remaining_minutes"):
            self.assertEqual(caller["with"][name], f"${{{{ inputs.{name} }}}}")
        command = self._qualification_command(
            "Run canonical protected physical campaign"
        )
        self.assertIn("-m synthran.physical_campaign", command)
        self.assertIn("--radio-unit", command)
        self.assertIn("--minimum-remaining-minutes", command)
        self.assertIn("--row-id", command)
        self.assertNotIn("--no-reservation", command)
        for text in (
            path.read_text(),
            (ROOT / ".github/workflows/_qualification.yml").read_text(),
        ):
            self.assertNotIn("reserve_r2lab.py", text)
            self.assertNotRegex(text, r"(?m)^\s*(?:pos|rhubarbe)\s+")
            self.assertNotIn("--mode book", text)

    def test_live_layers_keep_state_outside_every_cleaned_workspace(self):
        workflows = {
            path.name: path.read_text(encoding="utf-8")
            for path in (ROOT / ".github/workflows").glob("*.yml")
        }
        for name, text in workflows.items():
            with self.subTest(workflow=name):
                self.assertNotRegex(text, r"git\s+clean|git\s+reset\s+--hard")
                self.assertNotIn("clean: false", text)
        text = workflows["_qualification.yml"]
        steps = [
            step
            for job in yaml.safe_load(text)["jobs"].values()
            for step in job.get("steps", [])
        ]
        live_roots = {
            step["name"]: set(
                re.findall(r'(?:--live-root |live_root=)"([^"]+)"', step["run"])
            )
            - {"${live_root}"}
            for step in steps
            if "--live-root" in step.get("run", "")
        }
        rfsim = {"${HOME}/.synthran/live-rfsim-qualification"}
        software_steps = [
            name
            for name in live_roots
            if name.startswith("RFSIM row ") or "software campaign" in name
        ]
        self.assertEqual(len(software_steps), 11)
        self.assertEqual(
            live_roots,
            {
                "Ensure SOP baseline before counted campaign": rfsim,
                **{name: rfsim for name in software_steps},
                "Run canonical protected physical campaign": {
                    "${HOME}/.synthran/live-r2lab-qualification"
                },
            },
        )
        for step in steps:
            if step.get("uses", "").startswith("actions/checkout@"):
                path = step["with"]["path"]
                self.assertTrue(path == "target" or path.startswith("target/"))
        # Every removal is a disposable path of this run; only the controller
        # layer removes the checkout-local state directory.
        removals = re.findall(r"rm -rf (\S+)", text)
        self.assertEqual(
            sorted(removals),
            sorted(
                [
                    '"${bootstrap}"',
                    '"${evidence_root}"',
                    '"${QUALIFICATION_BOOTSTRAP_ROOT:-}"',
                    '"${GITHUB_WORKSPACE}/target/.synthran"',
                ]
            ),
        )
        guarded = text[: text.index('rm -rf "${GITHUB_WORKSPACE}/target/.synthran"')]
        self.assertTrue(
            guarded.rstrip().endswith('if [[ "${LAYER}" == "controller" ]]; then')
        )
        self.assertNotRegex(text, r"rm -rf[^\n]*(HOME|live)")

    def test_ci_moves_to_duckburg_only_through_the_runner_switch(self):
        ci = yaml.safe_load((ROOT / ".github/workflows/ci.yml").read_text())
        for job_name in ("quality", "python", "contracts", "deployment", "package"):
            self.assertEqual(
                ci["jobs"][job_name]["with"]["runner"],
                "${{ " + CI_RUNNER_SWITCH + " }}",
                job_name,
            )
        for name in CI_RUNNER_INPUT_WORKFLOWS:
            workflow = yaml.safe_load((ROOT / ".github/workflows" / name).read_text())
            runner = workflow["on"]["workflow_call"]["inputs"]["runner"]
            self.assertEqual(runner["type"], "string", name)
            self.assertEqual(runner["default"], '"ubuntu-24.04"', name)
        deployment = yaml.safe_load(
            (ROOT / ".github/workflows/_deployment.yml").read_text()
        )
        bootstrap = deployment["jobs"]["hosted_bootstrap"]
        self.assertEqual(bootstrap["runs-on"], "ubuntu-24.04")
        self.assertEqual(bootstrap["if"], "${{ inputs.runner == '\"ubuntu-24.04\"' }}")

    def test_duckburg_jobs_use_its_native_python(self):
        hosted = "${{ inputs.runner == '\"ubuntu-24.04\"' }}"
        native = "${{ inputs.runner != '\"ubuntu-24.04\"' }}"
        for name in CI_RUNNER_INPUT_WORKFLOWS:
            workflow = yaml.safe_load((ROOT / ".github/workflows" / name).read_text())
            for job_name, job in workflow["jobs"].items():
                steps = job["steps"]
                names = [step.get("name", "") for step in steps]
                setup = [
                    index
                    for index, step in enumerate(steps)
                    if "actions/setup-python" in step.get("uses", "")
                ]
                self.assertEqual(len(setup), 1, (name, job_name))
                index = setup[0]
                if job_name == "hosted_bootstrap":
                    self.assertNotIn("Use native Python 3.11 on Duckburg", names)
                    continue
                self.assertEqual(steps[index]["if"], hosted, (name, job_name))
                native_step = steps[index + 1]
                self.assertEqual(
                    native_step["name"], "Use native Python 3.11 on Duckburg"
                )
                self.assertEqual(native_step["if"], native, (name, job_name))
                self.assertIn("python3.11 -m venv", native_step["run"])
        python = (ROOT / ".github/workflows/_python.yml").read_text()
        self.assertIn("inputs.full && inputs.runner == '\"ubuntu-24.04\"' && ", python)

    def test_reusable_execution_preserves_hosted_and_external_boundaries(self):
        workflow = yaml.safe_load(
            (ROOT / ".github/workflows/_deployment.yml").read_text()
        )
        for job, session in (
            ("sources", "deployment_rows"),
            ("sources", "deployment_sources"),
            ("hosted_bootstrap", "hosted_bootstrap"),
        ):
            definition = workflow["jobs"][job]
            self.assertEqual(
                definition["runs-on"],
                "ubuntu-24.04"
                if job == "hosted_bootstrap"
                else "${{ fromJSON(inputs.runner) }}",
            )
            self.assertTrue(
                any(
                    step.get("run") == f"python -m nox -s {session}"
                    for step in definition["steps"]
                )
            )
        # One job runs every canonical row; no per-row matrix job remains.
        self.assertEqual(
            set(workflow["jobs"]), {"deployment", "sources", "hosted_bootstrap"}
        )
        for job_name in ("sources",):
            for step in workflow["jobs"][job_name]["steps"]:
                inputs = step.get("with", {})
                if step.get("uses", "").startswith("actions/checkout@") and inputs.get(
                    "repository"
                ):
                    self.assertIs(
                        inputs.get("persist-credentials"),
                        False,
                        (job_name, step.get("name")),
                    )
        oai_fetch_steps = [
            step
            for step in workflow["jobs"]["sources"]["steps"]
            if step.get("name") == "Fetch pinned OAI helper"
        ]
        self.assertEqual(len(oai_fetch_steps), 1)
        for step in oai_fetch_steps:
            command = step.get("run", "")
            self.assertIn("fetch_pinned_public_source.sh", command)
            self.assertIn("sopnode/oai5g-rru.git", command)
            self.assertIn(
                "9d7f2df8e98527c1a3b05c6352b167e8e9ce7c19",
                command,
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
