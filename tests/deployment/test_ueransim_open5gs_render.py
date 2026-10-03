"""Pinned Open5GS UERANSIM Kustomize render contract."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

from jinja2 import Environment, StrictUndefined
import pytest
import yaml

from synthran.testbed.inventory import resolve_network_profile

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "deployment/group_vars/all/network_profile_default.yaml"
CATALOG = ROOT / "deployment/group_vars/all/ue_catalog.yaml"
TOPOLOGY = ROOT / "deployment/topology.yml"
OPEN5GS_DEFAULTS = ROOT / "deployment/roles/5g/open5gs/config/defaults/main.yml"
OPEN5GS_CONFIG = ROOT / "deployment/roles/5g/ueransim/config/tasks/config_open5gs.yml"
UE_TEMPLATE = ROOT / "deployment/roles/5g/ueransim/config/templates/ue-config.j2"
SLICE_SD_TEMPLATE = ROOT / "deployment/roles/5g/ueransim/config/templates/slice_sd.j2"


def _fixture_root(request) -> Path:
    value = request.config.getoption("open5gs_root")
    if not value:
        message = "Open5GS UERANSIM render requires --open5gs-root"
        if request.config.getoption("require_deployment_inputs"):
            pytest.fail(message)
        pytest.skip(message)
    root = Path(value).expanduser().resolve()
    assert root.is_dir(), f"missing selected Open5GS checkout: {root}"
    return root


def _kubectl(request) -> str:
    executable = shutil.which("kubectl")
    if executable:
        return executable
    if request.config.getoption("require_deployment_inputs"):
        pytest.fail("Open5GS UERANSIM render requires kubectl kustomize")
    pytest.skip("Open5GS UERANSIM render requires kubectl kustomize")


def _git_head(root: Path) -> str:
    return subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True,
        text=True,
        capture_output=True,
    ).stdout.strip()


def _task(tasks: list[dict], name: str) -> dict:
    return next(task for task in tasks if task.get("name") == name)


def _assert_production_placement_contract() -> None:
    tasks = yaml.safe_load(OPEN5GS_CONFIG.read_text(encoding="utf-8"))
    selector = 'kubernetes.io/hostname" = "{{ ran_node_name }}'
    gnb = _task(tasks, "Pin ueransim gNB to the selected RAN node (open5gs)")
    ue = _task(tasks, "Pin ueransim UEs to the selected RAN node (open5gs)")

    gnb_argv = gnb["ansible.builtin.command"]["argv"]
    ue_argv = ue["ansible.builtin.command"]["argv"]
    assert selector in gnb_argv[-2]
    assert selector in ue_argv[-2]
    assert gnb_argv[-1].endswith("/ueransim-gnb/gnb-deployment.yaml")
    assert ue_argv[-1].endswith("/ueransim-ue/ue{{ item }}/ue-deployment.yaml")
    assert ue["loop"] == [1, 2, 3]


def _jinja() -> Environment:
    return Environment(
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        autoescape=False,
    )


def _selected_sd(entry: dict) -> str:
    return (
        _jinja()
        .from_string(SLICE_SD_TEMPLATE.read_text(encoding="utf-8"))
        .render(sl_item=entry)
        .strip()
    )


def _selected_slice(profile: dict, name: str) -> dict:
    return next(entry for entry in profile["slices"] if entry["name"] == name)


def _patch_manifest_placement(path: Path) -> None:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    document["spec"]["template"]["spec"]["nodeSelector"] = {
        "kubernetes.io/hostname": "ran-ci"
    }
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def _stage_inputs(source: Path, staged: Path) -> tuple[dict, dict]:
    shutil.copytree(source / "ueransim", staged)
    profile, _ = resolve_network_profile(
        {
            "network_profile": "default",
            "network_profile_file": str(PROFILE),
            "ue_catalog_file": str(CATALOG),
            "ues": ["uesim01", "uesim02", "uesim03"],
            "ue_slices": {
                "uesim01": "slice1",
                "uesim02": "slice2",
                "uesim03": "slice1",
            },
            "platform": "rfsim",
        }
    )
    topology = yaml.safe_load(TOPOLOGY.read_text(encoding="utf-8"))["rans"]["ueransim"][
        "open5gs"
    ]
    network = topology["network"]

    gnb_path = staged / "ueransim-gnb/config/open5gs-gnb.yaml"
    gnb = yaml.safe_load(gnb_path.read_text(encoding="utf-8"))
    gnb.update(
        {
            "mcc": profile["plmn"]["mcc"],
            "mnc": profile["plmn"]["mnc"],
            "tac": int(profile["plmn"]["tac"]),
            "linkIp": "0.0.0.0",
            "ngapIp": network["gnb_ip"],
            "gtpIp": network["gnb_ip"],
            "slices": [
                {"sst": int(entry["sst"]), "sd": _selected_sd(entry)}
                for entry in profile["slices"]
            ],
        }
    )
    gnb_path.write_text(yaml.safe_dump(gnb, sort_keys=False), encoding="utf-8")
    _patch_manifest_placement(staged / "ueransim-gnb/gnb-deployment.yaml")

    template = _jinja().from_string(UE_TEMPLATE.read_text(encoding="utf-8"))
    for index, ue in enumerate(profile["ues"].values(), 1):
        selected_slice = _selected_slice(profile, ue["slice"])
        config = template.render(
            fiveg=profile,
            ue_data=ue,
            slice_data=selected_slice,
            curr_sd=_selected_sd(selected_slice),
            ueransim_open5gs_network=network,
        )
        (staged / f"ueransim-ue/ue{index}/ue{index}.yaml").write_text(
            config,
            encoding="utf-8",
        )
        deployment = staged / f"ueransim-ue/ue{index}/ue-deployment.yaml"
        document = yaml.safe_load(deployment.read_text(encoding="utf-8"))
        document["spec"]["replicas"] = 0
        document["spec"]["template"]["spec"]["nodeSelector"] = {
            "kubernetes.io/hostname": "ran-ci"
        }
        deployment.write_text(
            yaml.safe_dump(document, sort_keys=False),
            encoding="utf-8",
        )
    return profile, topology


def _kustomize(kubectl: str, root: Path) -> list[dict]:
    result = subprocess.run(
        [kubectl, "kustomize", str(root)],
        check=True,
        text=True,
        capture_output=True,
    )
    return [document for document in yaml.safe_load_all(result.stdout) if document]


def _component(documents: list[dict], kind: str, component: str) -> list[dict]:
    return [
        document
        for document in documents
        if document.get("kind") == kind
        and document.get("metadata", {}).get("labels", {}).get("component") == component
    ]


def test_pinned_open5gs_ueransim_render(matrix_row, request, tmp_path):
    if (
        matrix_row["state"] == "unsupported"
        or matrix_row["core"] != "open5gs"
        or matrix_row["ran"] != "ueransim"
    ):
        pytest.skip("row does not use the pinned Open5GS UERANSIM manifest tree")

    source = _fixture_root(request)
    kubectl = _kubectl(request)
    expected = yaml.safe_load(OPEN5GS_DEFAULTS.read_text(encoding="utf-8"))[
        "repo_branch"
    ]
    assert _git_head(source) == expected
    _assert_production_placement_contract()

    staged = tmp_path / "ueransim"
    profile, topology = _stage_inputs(source, staged)

    gnb_documents = _kustomize(kubectl, staged / "ueransim-gnb")
    gnb_deployments = _component(gnb_documents, "Deployment", "gnb")
    assert len(gnb_deployments) == 1
    gnb_deployment = gnb_deployments[0]
    assert gnb_deployment["metadata"]["namespace"] == "open5gs"
    assert gnb_deployment["spec"]["template"]["spec"]["nodeSelector"] == {
        "kubernetes.io/hostname": "ran-ci"
    }
    networks = json.loads(
        gnb_deployment["spec"]["template"]["metadata"]["annotations"][
            "k8s.v1.cni.cncf.io/networks"
        ]
    )
    assert networks[0]["interface"] == "n3"
    assert networks[0]["ips"] == [f"{topology['network']['gnb_ip']}/24"]

    generated = [
        document
        for document in gnb_documents
        if document.get("kind") == "ConfigMap"
        and "open5gs-gnb.yaml" in document.get("data", {})
    ]
    assert len(generated) == 1
    gnb = yaml.safe_load(generated[0]["data"]["open5gs-gnb.yaml"])
    assert str(gnb["amfConfigs"][0]["address"]) == str(
        topology["transport"]["endpoints"]["amf_ngap_ip"]
    )
    assert str(gnb["ngapIp"]) == str(topology["network"]["gnb_ip"])
    assert str(gnb["gtpIp"]) == str(topology["network"]["gnb_ip"])
    assert {(item["sst"], str(item["sd"])) for item in gnb["slices"]} == {
        (int(entry["sst"]), _selected_sd(entry)) for entry in profile["slices"]
    }

    ue_documents = _kustomize(kubectl, staged / "ueransim-ue")
    deployments = _component(ue_documents, "Deployment", "ue")
    assert len(deployments) == len(profile["ues"])
    for deployment in deployments:
        assert deployment["metadata"]["namespace"] == "open5gs"
        assert deployment["spec"]["replicas"] == 0
        assert deployment["spec"]["template"]["spec"]["nodeSelector"] == {
            "kubernetes.io/hostname": "ran-ci"
        }

    configs = {
        key: yaml.safe_load(value)
        for document in ue_documents
        if document.get("kind") == "ConfigMap"
        for key, value in document.get("data", {}).items()
        if key.startswith("ue") and key.endswith(".yaml")
    }
    assert len(configs) == len(profile["ues"])
    for index, ue in enumerate(profile["ues"].values(), 1):
        selected_slice = _selected_slice(profile, ue["slice"])
        config = configs[f"ue{index}.yaml"]
        imsi = f"{profile['plmn']['mcc']}{profile['plmn']['mnc']}{ue['imsi_suffix']}"
        assert config["supi"] == f"imsi-{imsi}"
        assert config["gnbSearchList"] == [topology["network"]["gnb_ip"]]
        assert config["sessions"][0]["apn"] == selected_slice["dnn"]
        assert config["sessions"][0]["slice"]["sst"] == int(selected_slice["sst"])
