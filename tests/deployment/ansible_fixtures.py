"""Local Ansible fixture invocation shared by source and disposable-host tests."""

import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures"


def fixture_environment(directory):
    return {
        **os.environ,
        "GITHUB_WORKSPACE": str(ROOT),
        "RUNNER_TEMP": str(directory),
        "SYNTHRAN_BOOTSTRAP_FIXTURE": str(directory / "synthran-bootstrap"),
        "ANSIBLE_CONFIG": str(ROOT / "deployment/ansible.cfg"),
        "ANSIBLE_ROLES_PATH": str(ROOT / "deployment/roles"),
        "ANSIBLE_FORCE_COLOR": "0",
    }


def run_fixture(name, directory):
    result = subprocess.run(
        ["bash", str(FIXTURES / name)],
        cwd=ROOT,
        env=fixture_environment(directory),
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    )
    (directory / (name + ".log")).write_text(result.stdout)
    assert result.returncode == 0, f"{name}:\n{result.stdout}"
    return result.stdout
