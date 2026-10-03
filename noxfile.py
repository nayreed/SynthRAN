"""Shared local/GitHub source-CI sessions for SynthRAN."""

from __future__ import annotations

from pathlib import Path
import os
import shutil
import tempfile

import nox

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
    session.run("python", "-m", "unittest", "tests.test_retirement_surface", "-v")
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
        "test_ci_inventory.py",
        "test_workflow_migration.py",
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
        "python", "-m", "synthran.testbed.support.reference_checkout", silent=True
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
