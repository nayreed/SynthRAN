"""Shared local/GitHub source-CI sessions for SynthRAN."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import os
import shutil
import tempfile
import tomllib

import nox
from nox.command import CommandFailed

PYTHON = "3.11"
PYTEST_DEPS = ("pytest==9.1.1", "pytest-cov==7.1.0")
BUILD_DEPS = ("build==1.6.1", "twine==7.0.0", "pytest==9.1.1")
RUFF_DEPS = ("ruff==0.16.9",)
SOURCE_QUALITY_DEPS = (
    "shellcheck-py==0.11.0.1",
    "yamllint==1.38.0",
    "actionlint-py==1.7.12.25",
    "pyflakes==4.0.1",
    "mypy==2.3.1",
    "PyYAML==6.0.3",
    "jsonschema==4.26.0",
)
ANSIBLE_QUALITY_DEPS = (
    "ansible-core==2.19.13",
    "ansible-lint==26.9.0",
)
SECURITY_DEPS = ("pip-audit==2.10.1", "detect-secrets==1.5.0")
RELEASE_DEPS = ("cyclonedx-bom==7.5.0",)

nox.options.sessions = ["quality", "tests", "contracts", "deployment", "package"]
nox.options.error_on_missing_interpreters = True
nox.options.stop_on_first_error = True

ROOT = Path(__file__).parent
ANSIBLE_ROLES_PATH = "synthran/services/ansible/roles:synthran/execution/ansible/roles"
ANSIBLE_PLAYBOOKS = (
    "synthran/execution/ansible/playbooks/service.yml",
    "synthran/execution/ansible/playbooks/cleanup.yml",
    "synthran/execution/ansible/playbooks/publish.yml",
    "synthran/execution/ansible/playbooks/qualify_wrong_route.yml",
    "synthran/execution/ansible/playbooks/collect.yml",
    "synthran/execution/ansible/playbooks/prepare.yml",
    "synthran/execution/ansible/playbooks/recover.yml",
)
TYPECHECK_TARGETS = (
    "synthran/core",
    "synthran/testbed/support/reference_checkout.py",
    "synthran/testbed/cluster_identity.py",
    "synthran/testbed/support/image_digest.py",
)


@nox.session(python=PYTHON)
def quality(session: nox.Session) -> None:
    """Reject cheap source defects before expensive CI blocks start."""
    session.run(
        "python",
        "-m",
        "compileall",
        "-q",
        "synthran",
        "tests",
        "tools",
        "deployment",
        "noxfile.py",
    )
    session.run(
        "python",
        "-c",
        (
            "import synthran; from synthran.cli import parser; parser(); "
            "print('public package and CLI import OK')"
        ),
    )
    session.run("bash", "-n", "deploy.sh", external=True)
    session.run("bash", "-n", "teardown.sh", external=True)
    session.run("bash", "-n", "deployment/scripts/run_deployment.sh", external=True)
    session.run(
        "python",
        "-m",
        "unittest",
        "discover",
        "-s",
        "tests",
        "-p",
        "test_repository_sanity.py",
        "-v",
    )

    session.install(*RUFF_DEPS)
    session.run(
        "ruff",
        "format",
        "--check",
        "--diff",
        "synthran",
        "tests",
        "tools",
        "deployment",
        "noxfile.py",
    )
    session.run(
        "ruff",
        "check",
        "synthran",
        "tests",
        "tools",
        "deployment",
        "noxfile.py",
    )

    session.install(*SOURCE_QUALITY_DEPS)
    session.run(
        "shellcheck",
        "deploy.sh",
        "teardown.sh",
        "deployment/scripts/run_deployment.sh",
        *map(str, sorted((ROOT / "tests/deployment/fixtures").glob("*.sh"))),
    )
    yaml_files = session.run(
        "git",
        "ls-files",
        "-z",
        "--",
        "*.yml",
        "*.yaml",
        "*.cff",
        external=True,
        silent=True,
    ).split("\0")
    session.run("yamllint", "--strict", *[path for path in yaml_files if path])
    session.run(
        "actionlint",
        "-shellcheck=shellcheck",
        "-pyflakes=pyflakes",
    )
    session.run(
        "mypy",
        "--strict",
        "--follow-imports=skip",
        *TYPECHECK_TARGETS,
    )
    for pattern in (
        "test_source_configs.py",
        "test_workflows.py",
        "test_coverage_policy.py",
    ):
        session.run(
            "python",
            "-m",
            "unittest",
            "discover",
            "-s",
            "tests",
            "-p",
            pattern,
            "-v",
        )

    session.install(*ANSIBLE_QUALITY_DEPS)
    env = {"ANSIBLE_ROLES_PATH": ANSIBLE_ROLES_PATH}
    session.run(
        "ansible-lint",
        "--profile=safety",
        *ANSIBLE_PLAYBOOKS,
        env=env,
    )


def _run_python_tests(session: nox.Session, *, coverage: bool) -> None:
    session.install("-e", ".[model,deployment]")
    session.install("pytest==9.1.1")
    if coverage:
        session.install("pytest-cov==7.1.0")
    session.run(
        "python",
        "-c",
        (
            "import importlib, pkgutil, synthran; "
            "modules = [item.name for item in pkgutil.walk_packages("
            "synthran.__path__, synthran.__name__ + '.')]; "
            "[importlib.import_module(name) for name in modules]; "
            "print(f'imported {len(modules)} synthran modules')"
        ),
    )
    pytest_args = ["python", "-m", "pytest", "tests", "--ignore=tests/deployment"]
    if coverage:
        pytest_args.extend(
            (
                "--cov=synthran",
                "--cov-report=term-missing",
                "--cov-report=xml:.nox/coverage.xml",
                "--cov-report=json:.nox/coverage.json",
            )
        )
    session.run(*pytest_args)
    if coverage:
        session.run(
            "python",
            "-c",
            (
                "import json, pathlib; "
                "path = pathlib.Path('.nox/coverage.json'); "
                "totals = json.loads(path.read_text(encoding='utf-8'))['totals']; "
                "summary = ("
                "'## Python 3.11 coverage\\n\\n'"
                "f\"- Total: {totals['percent_covered']:.2f}%\\n\""
                "f\"- Statements: {totals['num_statements']}\\n\""
                "f\"- Missing statements: {totals['missing_lines']}\\n\""
                "f\"- Branches: {totals['num_branches']}\\n\""
                "f\"- Partial branches: {totals['num_partial_branches']}\\n\""
                "); "
                "pathlib.Path('.nox/coverage-summary.md').write_text("
                "summary, encoding='utf-8')"
            ),
        )


@nox.session(python=PYTHON)
def tests(session: nox.Session) -> None:
    """Authoritative Python 3.11 suite and coverage producer."""
    _run_python_tests(session, coverage=True)


@nox.session(python="3.12")
def tests312(session: nox.Session) -> None:
    """Run the full source suite on supported Python 3.12."""
    _run_python_tests(session, coverage=False)


@nox.session(python="3.13")
def tests313(session: nox.Session) -> None:
    """Run the full source suite on supported Python 3.13."""
    _run_python_tests(session, coverage=False)


@nox.session(python=PYTHON)
def contracts(session: nox.Session) -> None:
    """Run permanent deterministic platform contract tests."""
    session.install("-e", ".[model,deployment]")
    session.install("pytest==9.1.1")
    session.run("python", "-m", "pytest", "tests/platform", "-q")


@nox.session(python=PYTHON)
def deployment(session: nox.Session) -> None:
    """Portable deployment contracts that do not claim live SOP/RF evidence."""
    session.install("-e", ".[deployment]")
    session.install(*PYTEST_DEPS)
    session.run(
        "python",
        "-m",
        "pytest",
        "tests/test_qualification.py",
        "tests/deployment",
        "-q",
    )
    env = {"ANSIBLE_ROLES_PATH": ANSIBLE_ROLES_PATH}
    for playbook in ANSIBLE_PLAYBOOKS:
        session.run(
            "ansible-playbook",
            "--syntax-check",
            "-i",
            "localhost,",
            playbook,
            env=env,
        )


@nox.session(python=PYTHON)
def package(session: nox.Session) -> None:
    """Qualify built archives and their installed runtime outside the checkout."""
    session.install(*BUILD_DEPS)
    output = ROOT / "artifacts/package"
    shutil.rmtree(output, ignore_errors=True)
    output.mkdir(parents=True)
    staging = Path(session.create_tmp()).resolve() / "source"
    shutil.rmtree(staging, ignore_errors=True)
    staging.mkdir()
    tracked = session.run("git", "ls-files", "-z", external=True, silent=True).split(
        "\0"
    )
    for name in filter(None, tracked):
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, target)
    session.run("python", "-m", "build", "--outdir", str(output), str(staging))
    archives = sorted(output.glob("*.whl")) + sorted(output.glob("*.tar.gz"))
    session.run("python", "-m", "twine", "check", "--strict", *map(str, archives))
    session.run(
        "python",
        "-m",
        "pytest",
        "tests/test_package.py",
        "-q",
        "--junitxml",
        str(output / "package-tests.xml"),
        env={"SYNTHRAN_PACKAGE_DIST": str(output)},
    )
    (wheel,) = output.glob("*.whl")
    with tempfile.TemporaryDirectory(prefix="synthran-installed-") as runtime_directory:
        runtime = Path(runtime_directory)
        session.run("python", "-m", "venv", str(runtime))
        python = str(runtime / "bin/python")
        smoke = str(ROOT / "tests/fixtures/installed_package_smoke.py")
        with session.chdir(runtime):
            session.run(python, "-I", "-m", "pip", "install", str(wheel), external=True)
            session.run(python, "-I", "-m", "pip", "check", external=True)
            session.run(python, "-I", smoke, "base", str(output), external=True)
            for command in (
                [],
                ["reader", "run"],
                ["model", "run"],
                ["workload", "validate"],
                ["results", "reconcile"],
            ):
                session.run(
                    str(runtime / "bin/synthran"),
                    *command,
                    "--help",
                    env={"PYTHONPATH": "", "PYTHONNOUSERSITE": "1"},
                    external=True,
                )
            session.run(
                python,
                "-I",
                "-m",
                "pip",
                "install",
                f"{wheel}[model,deployment]",
                external=True,
            )
            session.run(python, "-I", "-m", "pip", "check", external=True)
            session.run(python, "-I", smoke, "extras", str(output), external=True)


def _frozen_dependencies(session: nox.Session) -> Path:
    """Install every pinned dependency group and freeze the resolved set."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    pins = [
        *project["dependencies"],
        *(pin for group in project["optional-dependencies"].values() for pin in group),
    ]
    session.install(*pins)
    frozen = session.run("python", "-m", "pip", "freeze", silent=True)
    requirements = Path(session.create_tmp()).resolve() / "frozen-requirements.txt"
    requirements.write_text(
        "".join(f"{line}\n" for line in frozen.splitlines() if line.strip()),
        encoding="utf-8",
    )
    return requirements


@nox.session(python=PYTHON)
def security(session: nox.Session) -> None:
    """Audit every pinned dependency set and the tracked files for secrets."""
    requirements = _frozen_dependencies(session)
    session.install(*SECURITY_DEPS)
    policy = json.loads(
        (ROOT / "docs/ci/security-policy.json").read_text(encoding="utf-8")
    )
    today = datetime.date.today()
    ignored = [
        argument
        for entry in policy["python_vulnerabilities"]
        if datetime.date.fromisoformat(entry["review_by"]) >= today
        for argument in ("--ignore-vuln", entry["id"])
    ]
    session.run(
        "pip-audit",
        "--requirement",
        str(requirements),
        "--no-deps",
        "--disable-pip",
        "--strict",
        "--progress-spinner",
        "off",
        *ignored,
    )
    tracked = session.run("git", "ls-files", "-z", external=True, silent=True).split(
        "\0"
    )
    session.run(
        "detect-secrets-hook",
        "--baseline",
        ".secrets.baseline",
        *filter(None, tracked),
    )


@nox.session(python=PYTHON)
def release(session: nox.Session) -> None:
    """Write the SBOM, provenance and checksums for the packages built by `package`.

    Arguments after `--` are passed to tools/release_provenance.py, which needs
    `--sha` and `--version`.
    """
    dist = ROOT / "artifacts/package"
    output = ROOT / "artifacts/release"
    shutil.rmtree(output, ignore_errors=True)
    output.mkdir(parents=True)
    requirements = _frozen_dependencies(session)
    session.install(*RELEASE_DEPS)
    sbom = output / "sbom.cdx.json"
    session.run(
        "cyclonedx-py",
        "requirements",
        "--of",
        "JSON",
        "--output-reproducible",
        "-o",
        str(sbom),
        str(requirements),
    )
    session.run(
        "python",
        "tools/release_provenance.py",
        *session.posargs,
        "--dist",
        str(dist),
        "--requirements",
        str(requirements),
        "--sbom",
        str(sbom),
        "--output",
        str(output),
    )


EXTERNAL_CONTRACTS = (
    "test_5g_ansible_contract.py",
    "test_resource_authority_contract.py",
    "test_host_bootstrap_contract.py",
    "test_transport_contract.py",
    "test_core_lifecycle_contract.py",
    "test_core_profile_render.py",
    "test_srsran_contract.py",
    "test_srsran_rfsim_render.py",
    "test_oai_n320_contract.py",
    "test_r2lab_ue_lifecycle_contract.py",
    "test_ansible_execution.py",
)


def _deployment_execution_runtime(session: nox.Session) -> str:
    session.install("-e", ".[deployment]", "pytest==9.1.1")
    session.run(
        "ansible-galaxy",
        "collection",
        "install",
        "-r",
        "deployment/collections/requirements.yml",
    )
    return session.run(
        "python", "-m", "synthran", "testbed", "reference", silent=True
    ).strip()


@nox.session(python=PYTHON)
def deployment_sources(session: nox.Session) -> None:
    """Required pinned-source/render/registry checks with explicit external inputs."""
    reference = _deployment_execution_runtime(session)
    session.run("helm", "version", "--short", external=True)
    session.run(
        "python",
        "-m",
        "pytest",
        "-q",
        "--require-deployment-inputs",
        *[f"tests/deployment/{name}" for name in EXTERNAL_CONTRACTS],
        "--reference-root",
        reference,
        "--open5gs-root",
        "open5gs-source",
        "--free5gc-root",
        "free5gc-source",
        "--chart-root",
        "chart",
        "--helper-root",
        "oai5g-rru-reference",
        "--resolve-chart-images",
        "--junitxml",
        "artifacts/deployment-sources.xml",
        *session.posargs,
    )


SRSUE_RENDER_IMAGE = "ghcr.io/ziyad-mabrouk/srsue@sha256:" + "0" * 64


def _source_row_commands(row: dict, reference: str) -> list[tuple[str, list[str]]]:
    """The checks for one canonical matrix row, each as (label, argv)."""
    pytest = ["python", "-m", "pytest", "-q"]
    required = [*pytest, "--require-deployment-inputs"]
    commands = [
        (
            "Qualify canonical source row",
            [
                *required,
                "tests/deployment/test_source_qualification_matrix.py",
                "tests/deployment/test_ueransim_helm_render.py",
                "tests/deployment/test_ueransim_open5gs_render.py",
                "tests/deployment/test_oai_chart_render.py",
                "--source-row",
                row["id"],
                "--open5gs-root",
                "open5gs-source",
                "--free5gc-root",
                "free5gc-source",
                "--oai-chart-root",
                "oai-charts",
            ],
        )
    ]
    if row["needs_reference"]:
        commands.append(
            (
                "Verify pinned 5g-Ansible authority",
                [
                    *required,
                    "tests/deployment/test_5g_ansible_contract.py",
                    "--reference-root",
                    reference,
                ],
            )
        )
    if row["needs_open5gs"]:
        commands.append(
            (
                "Verify pinned Open5GS authority",
                [
                    *required,
                    "tests/deployment/test_core_lifecycle_contract.py::test_open5gs_lifecycle",
                    "--open5gs-root",
                    "open5gs-source",
                ],
            )
        )
    if row["needs_free5gc"]:
        commands.append(
            (
                "Verify pinned Free5GC lifecycle and Helm render",
                [
                    *required,
                    "tests/deployment/test_core_lifecycle_contract.py::test_free5gc_lifecycle",
                    "tests/deployment/test_core_profile_render.py::test_free5gc_profile",
                    "--reference-root",
                    reference,
                    "--free5gc-root",
                    "free5gc-source",
                ],
            )
        )
    if row["needs_oai_helper"]:
        commands.append(
            (
                "Verify pinned OAI helper authority",
                [
                    *required,
                    "tests/deployment/test_oai_n320_contract.py::test_helper",
                    "tests/deployment/test_oai_n320_contract.py::test_n300_helper",
                    "--helper-root",
                    "oai5g-rru-reference",
                ],
            )
        )
    if row["needs_srsran_chart"]:
        commands.append(
            (
                "Verify pinned srsRAN source and physical renders",
                [
                    *required,
                    "tests/deployment/test_srsran_contract.py",
                    "--reference-root",
                    reference,
                    "--chart-root",
                    "chart",
                ],
            )
        )
        if row["platform"] == "rfsim":
            commands.append(
                (
                    "Verify srsRAN RFSIM Helm render",
                    [
                        *required,
                        "tests/deployment/test_srsran_rfsim_render.py",
                        "--chart-root",
                        "chart",
                        "--ue-image",
                        SRSUE_RENDER_IMAGE,
                    ],
                )
            )
    if row["ran"] == "oai" and row["platform"] == "rfsim":
        commands.append(
            (
                "Verify OAI RFSIM UE contract",
                [*pytest, "tests/deployment/test_oai_rfsim_ue_contract.py"],
            )
        )
    if row["expected"] == "qualify":
        commands += [
            (
                "Syntax-check selected network playbook",
                [
                    "ansible-playbook",
                    "-i",
                    "localhost,",
                    "deployment/playbooks/network.yml",
                    "--syntax-check",
                    "-e",
                    f"core={row['core']}",
                    "-e",
                    f"ran={row['ran']}",
                    "-e",
                    f"platform={row['platform']}",
                    "-e",
                    f"rru={row['radio_unit']}",
                ],
            ),
            (
                "Verify selected cleanup source contract",
                [
                    *pytest,
                    "tests/deployment/test_selected_cleanup_contract.py::test_selected_cleanup_yaml_is_parseable",
                ],
            ),
        ]
    return commands


@nox.session(python=PYTHON)
def deployment_rows(session: nox.Session) -> None:
    """Every canonical matrix row against the pinned external sources, in one run.

    Each row runs all of its checks even after an earlier row failed; the
    session fails at the end when any check of any row failed. Positional
    arguments select rows by id.
    """
    reference = _deployment_execution_runtime(session)
    session.run("helm", "version", "--short", external=True)
    rows = json.loads(
        session.run(
            "python",
            "-m",
            "synthran.qualification.matrix",
            "--github-matrix",
            silent=True,
        )
    )["include"]
    selected = set(session.posargs)
    unknown = selected - {row["id"] for row in rows}
    if unknown:
        session.error("unknown matrix rows: " + ", ".join(sorted(unknown)))
    rows = [row for row in rows if not selected or row["id"] in selected]
    actions = os.environ.get("GITHUB_ACTIONS") == "true"
    env = {
        "ANSIBLE_CONFIG": str(Path("deployment/ansible.cfg").absolute()),
        "ANSIBLE_ROLES_PATH": str(Path("deployment/roles").absolute()),
    }
    results = []
    for index, row in enumerate(rows, 1):
        title = f"Row {index}/{len(rows)}: {row['id']} (expected {row['expected']})"
        print(f"::group::{title}" if actions else f"\n=== {title}", flush=True)
        failed = []
        for label, argv in _source_row_commands(row, reference):
            print(f"--- {label}", flush=True)
            try:
                session.run(*argv, env=env)
            except CommandFailed:
                failed.append(label)
        if actions:
            print("::endgroup::", flush=True)
        for label in failed:
            message = f"{row['id']}: {label} failed"
            print(
                f"::error title=Deployment source row::{message}"
                if actions
                else message
            )
        results.append((row, failed))

    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        lines = [
            "### Deployment source rows",
            "",
            "| # | Row | Expected | Result |",
            "|---|---|---|---|",
        ]
        for index, (row, failed) in enumerate(results, 1):
            outcome = "passed" if not failed else "failed: " + "; ".join(failed)
            lines.append(f"| {index} | `{row['id']}` | {row['expected']} | {outcome} |")
        with open(summary, "a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n\n")
    failures = [row["id"] for row, failed in results if failed]
    if failures:
        session.error(
            f"{len(failures)} of {len(results)} rows failed: " + ", ".join(failures)
        )
    session.log(f"all {len(results)} canonical source rows passed")


@nox.session(python=PYTHON)
def hosted_bootstrap(session: nox.Session) -> None:
    """Explicit disposable-host session; excluded from ordinary local source CI."""
    if (
        os.environ.get("GITHUB_ACTIONS") != "true"
        or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
    ):
        session.error("hosted_bootstrap requires a disposable GitHub-hosted runner")
    reference = _deployment_execution_runtime(session)
    session.run(
        "python",
        "-m",
        "pytest",
        "-q",
        "--require-deployment-inputs",
        "tests/deployment/test_hosted_bootstrap.py",
        "--run-hosted-bootstrap",
        "--reference-root",
        reference,
        "--junitxml",
        "artifacts/hosted-bootstrap.xml",
    )
