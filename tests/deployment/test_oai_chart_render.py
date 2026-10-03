"""Pinned OAI orchestration chart source/render contract for canonical rows."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ALL_VARS = ROOT / "deployment/group_vars/all/all.yml"
NETWORK = ROOT / "deployment/playbooks/network.yml"
OAI_DEFAULTS = ROOT / "deployment/roles/5g/oai/common/defaults/main.yml"
N320_NAD = ROOT / "deployment/roles/5g/oai/ran/files/r2lab_n320_ipvlan_nad.yaml"
RADIO_ENV_PATCHER = ROOT / "deployment/roles/5g/oai/setup/files/patch_oai_radio_env.py"
CORE_OVS_NAD_PATCHER = (
    ROOT / "deployment/roles/5g/oai/setup/files/patch_oai_core_ovs_nad.py"
)


def _source_authority() -> tuple[str, str]:
    values = yaml.safe_load(ALL_VARS.read_text(encoding="utf-8"))
    return (
        str(values["synthran_oai_charts_repository"]),
        str(values["synthran_oai_charts_revision"]),
    )


def _fixture_root(request) -> Path:
    value = request.config.getoption("oai_chart_root")
    if not value:
        message = "OAI chart render requires --oai-chart-root"
        if request.config.getoption("require_deployment_inputs"):
            pytest.fail(message)
        pytest.skip(message)
    root = Path(value).expanduser().resolve()
    assert root.is_dir(), f"missing selected OAI chart checkout: {root}"
    return root


def _helm_binary(request) -> str:
    executable = shutil.which("helm")
    if executable:
        return executable
    if request.config.getoption("require_deployment_inputs"):
        pytest.fail("OAI chart render requires Helm")
    pytest.skip("OAI chart render requires Helm")


def _assert_pinned_checkout(root: Path) -> None:
    repository, expected = _source_authority()
    assert repository == "https://github.com/openairinterface/orchestration.git"
    actual = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True,
        text=True,
        capture_output=True,
    ).stdout.strip()
    assert actual == expected

    defaults = OAI_DEFAULTS.read_text(encoding="utf-8")
    assert 'repo_oai_cn5g_fed: "{{ synthran_oai_charts_repository }}"' in defaults
    assert 'tag_oai_cn5g_fed: "{{ synthran_oai_charts_revision }}"' in defaults

    network = NETWORK.read_text(encoding="utf-8")
    assert "ls-remote" not in network
    assert "Resolve the OAI R2Lab charts branch once for this run" not in network
    assert expected in network
    assert repository in network

    setup = (ROOT / "deployment/roles/5g/oai/setup/tasks/main.yml").read_text(
        encoding="utf-8"
    )
    assert "patch_oai_radio_env.py" in setup
    assert "patch_oai_core_ovs_nad.py" in setup
    assert "oai-gnb" in setup and "oai-du" in setup


def _stage_gnb_chart(source: Path, destination: Path) -> Path:
    chart = destination / "oai-gnb"
    shutil.copytree(source / "oai-5g-ran/oai-gnb", chart)
    patched = subprocess.run(
        [
            sys.executable,
            str(RADIO_ENV_PATCHER),
            str(chart / "templates/deployment.yaml"),
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    assert patched.stdout.strip() in {"changed", "unchanged"}
    shutil.copy2(
        N320_NAD,
        chart / "templates/synthran-r2lab-n320-ipvlan-nad.yaml",
    )
    return chart


def _selected_values(chart: Path, row: dict, destination: Path) -> Path:
    values = yaml.safe_load((chart / "values.yaml").read_text(encoding="utf-8"))
    values["imagePullSecrets"] = []
    values["nodeSelector"] = {"kubernetes.io/hostname": "ran-ci"}

    if row["platform"] == "rfsim":
        values["multus"]["enabled"] = False
        values["config"]["radio"] = "rfsim"
    else:
        values["multus"]["enabled"] = True
        values["config"]["radio"] = "n3xx"
        for interface in values["multus"]["interfaces"]:
            interface["enabled"] = interface["name"] == "ru"
            if interface["name"] != "ru":
                continue
            interface.pop("defaultRoute", None)
            interface.pop("gateway", None)
            interface["hostInterface"] = "r2lab_usrp"
            interface["mode"] = "bridge"
            if row["radio_unit"] == "n300":
                interface["type"] = "macvlan"
                interface["ipAdd"] = "dhcp"
                interface["netmask"] = "24"
            else:
                interface["type"] = "ipvlan"
                interface["ipAdd"] = "192.168.235.120"
                interface["netmask"] = "24"
                interface["mode"] = "l2"
                interface.pop("vlan", None)

    path = destination / "values-oai-gnb.yaml"
    path.write_text(yaml.safe_dump(values, sort_keys=False), encoding="utf-8")
    return path


def _render(helm: str, chart: Path, values: Path) -> list[dict]:
    lint = subprocess.run(
        [helm, "lint", str(chart), "-f", str(values)],
        text=True,
        capture_output=True,
    )
    if lint.returncode != 0:
        debug = subprocess.run(
            [
                helm,
                "template",
                "oai-gnb",
                str(chart),
                "--namespace",
                "oai",
                "-f",
                str(values),
                "--debug",
            ],
            text=True,
            capture_output=True,
        )
        raise AssertionError(
            lint.stdout
            + lint.stderr
            + "\n--- helm template --debug ---\n"
            + debug.stdout
            + debug.stderr
        )
    rendered = subprocess.run(
        [
            helm,
            "template",
            "oai-gnb",
            str(chart),
            "--namespace",
            "oai",
            "-f",
            str(values),
        ],
        text=True,
        capture_output=True,
    )
    assert rendered.returncode == 0, rendered.stdout + rendered.stderr
    return [doc for doc in yaml.safe_load_all(rendered.stdout) if doc]


def _deployment(documents: list[dict]) -> dict:
    matches = [doc for doc in documents if doc.get("kind") == "Deployment"]
    assert len(matches) == 1
    return matches[0]


def _nad(documents: list[dict], name: str) -> tuple[dict, dict]:
    matches = [
        doc
        for doc in documents
        if doc.get("kind") == "NetworkAttachmentDefinition"
        and doc.get("metadata", {}).get("name") == name
    ]
    assert len(matches) == 1
    document = matches[0]
    return document, json.loads(document["spec"]["config"])


def _stage_oai_core_chart(source: Path, chart_name: str, destination: Path) -> Path:
    chart = destination / chart_name
    shutil.copytree(source / "oai-5g-core" / chart_name, chart)
    patched = subprocess.run(
        [
            sys.executable,
            str(CORE_OVS_NAD_PATCHER),
            str(chart / "templates/nad.yaml"),
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    assert patched.stdout.strip() == "changed"
    patched_again = subprocess.run(
        [
            sys.executable,
            str(CORE_OVS_NAD_PATCHER),
            str(chart / "templates/nad.yaml"),
        ],
        check=True,
        text=True,
        capture_output=True,
    )
    assert patched_again.stdout.strip() == "unchanged"
    return chart


def _render_core_chart(
    helm: str, chart: Path, values: Path, release: str = "oai-5g-basic"
) -> list[dict]:
    rendered = subprocess.run(
        [
            helm,
            "template",
            release,
            str(chart),
            "--namespace",
            "oai",
            "-f",
            str(values),
        ],
        text=True,
        capture_output=True,
    )
    assert rendered.returncode == 0, rendered.stdout + rendered.stderr
    return [doc for doc in yaml.safe_load_all(rendered.stdout) if doc]


def _core_ovs_values(
    chart: Path,
    destination: Path,
    *,
    interface_name: str,
    ip_address: str,
) -> Path:
    values = yaml.safe_load((chart / "values.yaml").read_text(encoding="utf-8"))
    values["imagePullSecrets"] = []
    values["multus"]["enabled"] = True
    for interface in values["multus"]["interfaces"]:
        selected = interface["name"] == interface_name
        interface["enabled"] = selected
        if not selected:
            continue
        interface["type"] = "ovs"
        interface["hostInterface"] = "n3br"
        interface["ipAdd"] = ip_address
        interface["netmask"] = "24"
        interface.pop("gateway", None)
        interface.pop("defaultRoute", None)
        interface["routes"] = ""
    path = destination / f"values-{chart.name}-{interface_name}.yaml"
    path.write_text(yaml.safe_dump(values, sort_keys=False), encoding="utf-8")
    return path


def _assert_core_ovs_attachment(
    documents: list[dict],
    *,
    nad_name: str,
    interface_name: str,
    address: str,
) -> None:
    deployment = _deployment(documents)
    annotation = deployment["spec"]["template"]["metadata"]["annotations"][
        "k8s.v1.cni.cncf.io/networks"
    ]
    assert nad_name in annotation
    assert f'"interface": "{interface_name}"' in annotation

    _, config = _nad(documents, nad_name)
    assert config["name"] == nad_name
    assert config["type"] == "ovs"
    assert config["bridge"] == "n3br"
    assert config["ipam"]["type"] == "static"
    assert config["ipam"]["addresses"] == [{"address": f"{address}/24"}]
    assert "master" not in config


def test_oai_core_ovs_nads_render_for_split_transport(matrix_row, request, tmp_path):
    if matrix_row["state"] == "unsupported" or matrix_row["core"] != "oai":
        pytest.skip("row does not deploy the pinned OAI core charts")

    source = _fixture_root(request)
    _assert_pinned_checkout(source)
    helm = _helm_binary(request)

    cases = (
        ("oai-amf", "n2", "192.168.3.201"),
        ("oai-upf", "n3", "192.168.3.202"),
    )
    for chart_name, interface_name, address in cases:
        case_root = tmp_path / chart_name
        case_root.mkdir()
        chart = _stage_oai_core_chart(source, chart_name, case_root)
        values = _core_ovs_values(
            chart,
            case_root,
            interface_name=interface_name,
            ip_address=address,
        )
        documents = _render_core_chart(helm, chart, values)
        _assert_core_ovs_attachment(
            documents,
            nad_name=f"oai-5g-basic-{interface_name}",
            interface_name=interface_name,
            address=address,
        )


def test_pinned_oai_chart_source_and_render(matrix_row, request, tmp_path):
    if matrix_row["state"] == "unsupported" or not (
        matrix_row["core"] == "oai" or matrix_row["ran"] == "oai"
    ):
        pytest.skip("row does not consume the pinned OAI orchestration source")

    source = _fixture_root(request)
    _assert_pinned_checkout(source)

    if matrix_row["ran"] != "oai":
        return

    helm = _helm_binary(request)
    chart = _stage_gnb_chart(source, tmp_path)
    values = _selected_values(chart, matrix_row, tmp_path)
    documents = _render(helm, chart, values)

    deployment = _deployment(documents)
    assert deployment["spec"]["template"]["spec"]["nodeSelector"] == {
        "kubernetes.io/hostname": "ran-ci"
    }

    annotations = deployment["spec"]["template"]["metadata"].get("annotations", {})
    if matrix_row["platform"] == "rfsim":
        assert "k8s.v1.cni.cncf.io/networks" not in annotations
        assert not any(
            doc.get("kind") == "NetworkAttachmentDefinition" for doc in documents
        )
        return

    assert "oai-gnb-ru" in annotations["k8s.v1.cni.cncf.io/networks"]
    _, config = _nad(documents, "oai-gnb-ru")

    if matrix_row["radio_unit"] == "n300":
        plugin = config["plugins"][0]
        assert plugin["type"] == "macvlan"
        assert plugin["master"] == "r2lab_usrp"
        assert plugin["ipam"]["type"] == "dhcp"
    else:
        plugin = config["plugins"][0]
        assert plugin["type"] == "ipvlan"
        assert plugin["master"] == "r2lab_usrp"
        assert plugin["mode"] == "l2"
        assert plugin["ipam"]["addresses"] == [{"address": "192.168.235.120/24"}]
