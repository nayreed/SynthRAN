"""Explicit inputs for pinned external deployment contracts."""

from pathlib import Path
import shutil
import subprocess
import sys
import re

import pytest


def pytest_addoption(parser):
    group = parser.getgroup("deployment contracts")
    for option in (
        "reference-root",
        "open5gs-root",
        "free5gc-root",
        "chart-root",
        "helper-root",
        "oai-chart-root",
        "ue-image",
    ):
        group.addoption("--" + option, default=None)
    group.addoption("--require-deployment-inputs", action="store_true", default=False)
    group.addoption("--source-row", default=None)
    group.addoption("--run-hosted-bootstrap", action="store_true", default=False)
    group.addoption("--resolve-chart-images", action="store_true", default=False)


def input_value(request, option):
    value = request.config.getoption(option)
    if value:
        return value
    message = f"external contract needs explicit --{option.replace('_', '-')}"
    if request.config.getoption("require_deployment_inputs"):
        pytest.fail(message)
    pytest.skip(message)


def input_path(request, option):
    path = Path(input_value(request, option)).expanduser().resolve()
    assert path.is_dir(), f"missing selected checkout: {path}"
    return path


@pytest.fixture
def reference_root(request):
    return input_path(request, "reference_root")


@pytest.fixture
def open5gs_root(request):
    return input_path(request, "open5gs_root")


@pytest.fixture
def free5gc_root(request):
    return input_path(request, "free5gc_root")


@pytest.fixture
def chart_root(request):
    return input_path(request, "chart_root")


@pytest.fixture
def helper_root(request):
    return input_path(request, "helper_root")


@pytest.fixture
def oai_chart_root(request):
    return input_path(request, "oai_chart_root")


@pytest.fixture
def ue_image(request):
    if not request.config.getoption("resolve_chart_images"):
        return input_value(request, "ue_image")
    import yaml

    chart = input_path(request, "chart_root")
    resolved = []
    for relative in (
        "charts/srsue/values.yaml",
        "charts/srsran-gnb/values-n320-n78-20MHz.yaml",
    ):
        values = yaml.safe_load((chart / relative).read_text())["image"]
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "synthran.testbed.support.image_digest",
                "--repository",
                values["repository"],
                "--tag",
                str(values["tag"]),
            ],
            text=True,
            capture_output=True,
        )
        assert result.returncode == 0, result.stderr
        image = result.stdout.strip()
        assert re.fullmatch(r"[A-Za-z0-9._/-]+@sha256:[0-9a-f]{64}", image), image
        resolved.append(image)
        request.node.user_properties.append(("resolved_image", image))
    return resolved[0]


@pytest.fixture
def helm(request):
    executable = shutil.which("helm")
    if executable:
        return executable
    if request.config.getoption("require_deployment_inputs"):
        pytest.fail("selected render contract requires Helm")
    pytest.skip("external render contract requires Helm")


def pytest_generate_tests(metafunc):
    if "matrix_row" not in metafunc.fixturenames:
        return
    from synthran import qualification

    selected = metafunc.config.getoption("source_row")
    if selected:
        rows = [qualification.deployment_row_by_id(selected)]
    else:
        rows = qualification.load_matrix()["rows"]
    metafunc.parametrize("matrix_row", rows, ids=[row["id"] for row in rows])
