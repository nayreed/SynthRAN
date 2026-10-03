"""Disposable GitHub-hosted bootstrap execution; never runs by implicit discovery."""

import os
from pathlib import Path
import subprocess

import pytest

from tests.deployment.ansible_fixtures import run_fixture


@pytest.fixture
def disposable_host(request):
    if not request.config.getoption("run_hosted_bootstrap"):
        pytest.skip(
            "requires explicit --run-hosted-bootstrap on a disposable hosted runner"
        )
    assert os.environ.get("GITHUB_ACTIONS") == "true"
    assert os.environ.get("RUNNER_ENVIRONMENT") == "github-hosted"
    subprocess.run(["sudo", "-n", "true"], check=True)


def test_mounted_and_unmounted_storage(disposable_host, tmp_path):
    run_fixture("storage_validation.sh", tmp_path)


def test_fresh_and_preserved_bootstrap(disposable_host, reference_root, tmp_path):
    assert reference_root.is_dir()
    run_fixture("bootstrap_fixture.sh", tmp_path)
    originals = (Path("/usr/local/bin/yq"), Path("/opt/cni/bin/dhcp"))
    backups = {}
    for index, path in enumerate(originals):
        if path.exists() or path.is_symlink():
            backup = tmp_path / f"original-{index}"
            subprocess.run(["sudo", "cp", "-a", str(path), str(backup)], check=True)
            backups[path] = backup
    try:
        run_fixture("bootstrap_fresh.sh", tmp_path)
        run_fixture("bootstrap_preserve.sh", tmp_path)
    finally:
        for path in originals:
            subprocess.run(["sudo", "rm", "-f", str(path)], check=True)
            if path in backups:
                subprocess.run(
                    ["sudo", "cp", "-a", str(backups[path]), str(path)], check=True
                )
