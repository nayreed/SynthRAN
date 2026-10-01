"""Shared local/GitHub source-CI sessions for SynthRAN."""

from __future__ import annotations

from pathlib import Path

import nox

PYTHON = "3.11"
PYTEST_DEPS = ("pytest==9.1.1", "pytest-cov==7.1.0")
BUILD_DEPS = ("build==1.6.1",)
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
CONTRACT_CHECKS = (
    "tools/check_ambient_iot_observation_contract.py",
    "tools/check_ambient_iot_delivery_contract.py",
    "tools/check_cellular_reader_composition.py",
    "tools/check_cellular_reader_intent.py",
    "tools/check_cellular_reader_workload.py",
    "tools/check_cellular_reader_attachment.py",
    "tools/check_live_reader_execution.py",
    "tools/check_mqtt_service_contract.py",
    "tools/check_reader_path_plan.py",
    "tools/check_acceptance_contract.py",
)
TYPECHECK_TARGETS = (
    "synthran/reference_checkout.py",
    "synthran/cluster_identity.py",
    "synthran/image_digest.py",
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
    session.run("python", "-m", "tools.check_retirement")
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
        "shellcheck", "deploy.sh", "teardown.sh", "deployment/scripts/run_deployment.sh"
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
    pytest_args = ["python", "-m", "pytest", "tests"]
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
    """Deterministic platform contracts retained during checker migration."""
    session.install("-e", ".[model,deployment]")
    for check in CONTRACT_CHECKS:
        session.run("python", check)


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
    """Build the distributable package from a clean isolated session."""
    session.install(*BUILD_DEPS)
    dist_dir = Path(session.create_tmp()) / "dist"
    session.run(
        "python",
        "-m",
        "build",
        "--outdir",
        str(dist_dir),
        str(ROOT),
    )
