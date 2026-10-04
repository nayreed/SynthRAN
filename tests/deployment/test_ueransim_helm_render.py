"""Pinned downstream Helm render contract for canonical UERANSIM rows."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess

from jinja2 import Environment, StrictUndefined
import pytest
import yaml

from synthran.testbed import candidates
from synthran.testbed import scenario
from synthran.testbed.inventory import resolve_network_profile, resolve_topology
from synthran.testbed.state import build_ue_map

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "deployment/group_vars/all/network_profile_default.yaml"
CATALOG = ROOT / "deployment/group_vars/all/ue_catalog.yaml"
TOPOLOGY = ROOT / "deployment/topology.yml"
DEFAULTS = ROOT / "deployment/roles/5g/ueransim/config/defaults/main.yml"
DEPLOY_TASKS = ROOT / "deployment/roles/5g/ueransim/deploy/tasks"

N3_MASTER = '          "master": {{ .Values.global.n3network.masterIf | quote }},'
N3_ADAPTER = """          {{- if eq .Values.global.n3network.type "ovs" }}
          "bridge": {{ .Values.global.n3network.masterIf | quote }},
          {{- else }}
          "master": {{ .Values.global.n3network.masterIf | quote }},
          {{- end }}"""


def _jinja_environment() -> Environment:
    return Environment(
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        autoescape=False,
    )


def _render_template(path: Path, **variables: object) -> str:
    return (
        _jinja_environment()
        .from_string(path.read_text(encoding="utf-8"))
        .render(**variables)
    )


def _selected_slice(profile: dict, name: str) -> dict:
    return next(entry for entry in profile["slices"] if entry["name"] == name)


def _fixture_root(request) -> Path:
    value = request.config.getoption("free5gc_root")
    if not value:
        message = "UERANSIM Helm render requires --free5gc-root"
        if request.config.getoption("require_deployment_inputs"):
            pytest.fail(message)
        pytest.skip(message)
    root = Path(value).expanduser().resolve()
    assert root.is_dir(), f"missing selected Free5GC checkout: {root}"
    return root


def _helm_binary(request) -> str:
    executable = shutil.which("helm")
    if executable:
        return executable
    if request.config.getoption("require_deployment_inputs"):
        pytest.fail("UERANSIM Helm render requires Helm")
    pytest.skip("UERANSIM Helm render requires Helm")


def _assert_pinned_checkout(root: Path) -> None:
    expected = str(
        yaml.safe_load(DEFAULTS.read_text(encoding="utf-8"))["free5gc_repo_branch"]
    )
    actual = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "HEAD"],
        check=True,
        text=True,
        capture_output=True,
    ).stdout.strip()
    assert actual == expected


def _stage_chart(source: Path, destination: Path) -> Path:
    chart = destination / "ueransim-chart"
    shutil.copytree(source / "charts/ueransim", chart)
    n3_template = chart / "templates/gnb/gnb-n3-nad.yaml"
    source_text = n3_template.read_text(encoding="utf-8")
    assert source_text.count(N3_MASTER) == 1
    adapted = source_text.replace(N3_MASTER, N3_ADAPTER, 1)
    assert (
        adapted.count('"bridge": {{ .Values.global.n3network.masterIf | quote }}') == 1
    )
    n3_template.write_text(adapted, encoding="utf-8")
    return chart


def _scenario_document(row: dict, matrix: dict, slices: dict | None) -> dict:
    ues = list(matrix["ue_contracts"][row["ue_contract"]]["catalog_profiles"])
    if slices is None:
        slices = {
            device: ("slice1" if index % 2 else "slice2")
            for index, device in enumerate(ues, 1)
        }
    return {
        "deployment": {
            "core": row["core"],
            "ran": row["ran"],
            "platform": row["platform"],
            "network_profile": "default",
            "network_profile_file": str(PROFILE),
            "ue_catalog_file": str(CATALOG),
            "topology_file": str(TOPOLOGY),
            "ues": ues,
            "ue_slices": slices,
            "nodes": {
                "core": "core-ci",
                "ran": "ran-ci",
                "broker": "core-ci",
            },
            "host_vars": {
                "core-ci": {"ip": "192.0.2.10"},
                "ran-ci": {"ip": "192.0.2.11"},
            },
            "reservation": {"mode": "disabled", "host_preparation": "preserve"},
            "provider": {"mode": "disabled"},
            "r2lab_reservation": {"mode": "disabled"},
        }
    }


def _resolved_inputs(
    row: dict, tmp_path: Path, slices: dict | None = None
) -> tuple[dict, dict, list[dict]]:
    matrix = candidates.load_matrix()
    source = tmp_path / "scenario.yml"
    source.write_text(
        yaml.safe_dump(_scenario_document(row, matrix, slices), sort_keys=False),
        encoding="utf-8",
    )
    resolved = scenario.load_scenario(source, deployment_only=True)
    profile, _ = resolve_network_profile(resolved["deployment"])
    topology = resolve_topology(resolved["deployment"])
    return profile, topology, build_ue_map(resolved, profile)


def _production_release(core: str, ue: dict) -> str:
    tasks = yaml.safe_load(
        (DEPLOY_TASKS / f"sequential_ue_deploy_{core}.yml").read_text(encoding="utf-8")
    )
    install = next(
        step["kubernetes.core.helm"]
        for task in tasks
        for step in task.get("block", [task])
        if "kubernetes.core.helm" in step
    )
    if core == "oai":
        assert install["name"] == "{{ ue_leader.tunnel.ue_group.release }}"
        return ue["tunnel"]["ue_group"]["release"]
    assert install["name"] == "ueransim-{{ ue_item.key | lower }}"
    return f"ueransim-{ue['device'].lower()}"


def _pod_labels(documents: list[dict]) -> dict:
    deployment = _resource(documents, "Deployment", "ue")
    return deployment["spec"]["template"]["metadata"]["labels"]


def _assert_selectors_own_their_pods(
    core: str, ue_map: list[dict], pod_labels: dict[str, dict]
) -> None:
    for ue in ue_map:
        selector = ue["tunnel"]["pod_labels"]
        assert selector, f"{ue['device']} has no pod selector"
        matches = [
            release
            for release, labels in pod_labels.items()
            if all(labels.get(key) == value for key, value in selector.items())
        ]
        assert matches == [_production_release(core, ue)], (
            f"{ue['device']} selector {selector} matches {matches}"
        )


def _write_values(
    row: dict,
    profile: dict,
    topology: dict,
    ue_map: list[dict],
    tmp_path: Path,
) -> tuple[Path, list[tuple[dict, Path, dict, int]]]:
    net = topology["network"]
    if row["core"] == "oai":
        gnb_template = (
            ROOT
            / "deployment/roles/5g/ueransim/shared/templates/ueransim-gnb-values-oai.yaml.j2"
        )
        ue_template = (
            ROOT
            / "deployment/roles/5g/ueransim/shared/templates/ueransim-ue-values-oai.yaml.j2"
        )
        gnb_text = _render_template(
            gnb_template,
            profile=profile,
            net=net,
            ran_node_name="ran-ci",
            synthran_topology=topology,
        )
    else:
        gnb_template = (
            ROOT
            / "deployment/roles/5g/ueransim/config/templates/ueransim-gnb-values.yaml.j2"
        )
        ue_template = (
            ROOT
            / "deployment/roles/5g/ueransim/config/templates/ueransim-ue-values.yaml.j2"
        )
        gnb_text = _render_template(
            gnb_template,
            profile=profile,
            net=net,
            core_node_name="core-ci",
            ran_node_name="ran-ci",
            nic_interface="eth0",
            synthran_topology=topology,
        )

    gnb_values = tmp_path / "values-gnb.yaml"
    gnb_values.write_text(gnb_text, encoding="utf-8")

    ue_values: list[tuple[dict, Path, dict, int]] = []
    for entry in ue_map:
        group = entry["tunnel"].get("ue_group", {"member": 0, "size": 1})
        if group["member"] != 0:
            continue
        name = entry["device"]
        ue = profile["ues"][name]
        selected_slice = _selected_slice(profile, ue["slice"])
        rendered = _render_template(
            ue_template,
            profile=profile,
            net=net,
            ue_name=name,
            ue_data=ue,
            ue_count=group["size"],
            slice_data=selected_slice,
            ran_node_name="ran-ci",
        )
        path = tmp_path / f"values-{name}.yaml"
        path.write_text(rendered, encoding="utf-8")
        ue_values.append((entry, path, selected_slice, group["size"]))
    return gnb_values, ue_values


def _helm_render(
    helm: str,
    chart: Path,
    values: Path,
    namespace: str,
    release: str,
) -> list[dict]:
    lint = subprocess.run(
        [helm, "lint", str(chart), "-f", str(values)],
        text=True,
        capture_output=True,
    )
    assert lint.returncode == 0, lint.stderr
    rendered = subprocess.run(
        [
            helm,
            "template",
            release,
            str(chart),
            "--namespace",
            namespace,
            "-f",
            str(values),
        ],
        text=True,
        capture_output=True,
    )
    assert rendered.returncode == 0, rendered.stderr
    return [doc for doc in yaml.safe_load_all(rendered.stdout) if doc]


def _resource(documents: list[dict], kind: str, component: str) -> dict:
    matches = [
        doc
        for doc in documents
        if doc.get("kind") == kind
        and doc.get("metadata", {}).get("labels", {}).get("component") == component
    ]
    assert len(matches) == 1
    return matches[0]


def _assert_gnb_render(
    row: dict,
    profile: dict,
    topology: dict,
    documents: list[dict],
) -> str:
    deployment = _resource(documents, "Deployment", "gnb")
    assert deployment["spec"]["template"]["spec"]["nodeSelector"] == {
        "kubernetes.io/hostname": "ran-ci"
    }
    assert deployment["metadata"]["labels"]["app"] == "ueransim"
    service = _resource(documents, "Service", "gnb")
    assert service["metadata"]["labels"]["app"] == "ueransim"

    configmap = _resource(documents, "ConfigMap", "gnb")
    config = yaml.safe_load(configmap["data"]["gnb-config.yaml"])
    assert config["mcc"] == profile["plmn"]["mcc"]
    assert config["mnc"] == profile["plmn"]["mnc"]

    net = topology["network"]
    expected_amf = net["amf_ip"] if row["core"] == "oai" else net["n2"]["amf_ip"]
    expected_gtp = net["gnb_ip"] if row["core"] == "oai" else net["n3"]["gnb_ip"]
    assert str(config["amfConfigs"][0]["address"]) == str(expected_amf)
    assert str(config["gtpIp"]) == str(expected_gtp)

    ovs_nads = []
    for doc in documents:
        if doc.get("kind") != "NetworkAttachmentDefinition":
            continue
        plugin = json.loads(doc["spec"]["config"])["plugins"][0]
        if plugin["type"] == "ovs":
            ovs_nads.append((doc, plugin))
    assert len(ovs_nads) == 1
    nad, plugin = ovs_nads[0]
    assert plugin["bridge"] == topology["transport"]["workload_interfaces"]["ran"]["n3"]
    assert "master" not in plugin

    networks = json.loads(
        deployment["spec"]["template"]["metadata"]["annotations"][
            "k8s.v1.cni.cncf.io/networks"
        ]
    )
    n3_attachment = next(item for item in networks if item["interface"] == "n3")
    assert n3_attachment["name"] == nad["metadata"]["name"]
    expected_cidr = net["n3_cidr"] if row["core"] == "oai" else net["n3"]["cidr"]
    assert n3_attachment["ips"] == [f"{expected_gtp}/{expected_cidr}"]
    return service["metadata"]["name"]


def _assert_ue_render(
    profile: dict,
    name: str,
    selected_slice: dict,
    gnb_service_name: str,
    documents: list[dict],
    size: int = 1,
) -> None:
    deployment = _resource(documents, "Deployment", "ue")
    assert deployment["spec"]["template"]["spec"]["nodeSelector"] == {
        "kubernetes.io/hostname": "ran-ci"
    }
    assert deployment["metadata"]["labels"]["app"] == "ueransim"

    configmap = _resource(documents, "ConfigMap", "ue")
    config = yaml.safe_load(configmap["data"]["ue-config.yaml"])
    ue = profile["ues"][name]
    expected_imsi = (
        f"{profile['plmn']['mcc']}{profile['plmn']['mnc']}{ue['imsi_suffix']}"
    )
    assert config["supi"] == f"imsi-{expected_imsi}"
    assert config["sessions"][0]["apn"] == selected_slice["dnn"]
    assert config["sessions"][0]["slice"]["sst"] == int(selected_slice["sst"])
    assert config["gnbSearchList"] == [gnb_service_name]
    commands = [
        line.strip()
        for line in configmap["data"]["wrapper.sh"].splitlines()
        if line.strip().startswith("./nr-ue")
    ]
    expected = "./nr-ue -c ./config/ue-config.yaml"
    assert commands == [expected if size == 1 else f"{expected} -n {size}"]


def test_pinned_ueransim_chart_render(matrix_row, request, tmp_path):
    if (
        matrix_row["state"] == "unsupported"
        or matrix_row["ran"] != "ueransim"
        or matrix_row["core"] == "open5gs"
    ):
        pytest.skip("row does not use the pinned free5gc-helm UERANSIM chart")

    source = _fixture_root(request)
    helm = _helm_binary(request)
    _assert_pinned_checkout(source)
    chart = _stage_chart(source, tmp_path)

    profile, topology, ue_map = _resolved_inputs(matrix_row, tmp_path)
    gnb_values, ue_values = _write_values(
        matrix_row,
        profile,
        topology,
        ue_map,
        tmp_path,
    )

    gnb_documents = _helm_render(
        helm,
        chart,
        gnb_values,
        matrix_row["core"],
        f"synthran-{matrix_row['core']}-gnb",
    )
    gnb_service_name = _assert_gnb_render(matrix_row, profile, topology, gnb_documents)

    _assert_ue_releases(
        helm, chart, matrix_row["core"], profile, ue_map, ue_values, gnb_service_name
    )


def _assert_ue_releases(
    helm: str,
    chart: Path,
    core: str,
    profile: dict,
    ue_map: list[dict],
    ue_values: list[tuple[dict, Path, dict, int]],
    gnb_service_name: str,
) -> None:
    pod_labels = {}
    for leader, values, selected_slice, size in ue_values:
        release = _production_release(core, leader)
        documents = _helm_render(helm, chart, values, core, release)
        _assert_ue_render(
            profile,
            leader["device"],
            selected_slice,
            gnb_service_name,
            documents,
            size,
        )
        pod_labels[release] = _pod_labels(documents)
    _assert_selectors_own_their_pods(core, ue_map, pod_labels)


def test_pinned_chart_runs_consecutive_oai_ues_as_one_group(
    matrix_row, request, tmp_path
):
    if matrix_row["id"] != "oai-ueransim-rfsim":
        pytest.skip("UERANSIM UE groups run on the OAI core")
    source = _fixture_root(request)
    helm = _helm_binary(request)
    _assert_pinned_checkout(source)
    chart = _stage_chart(source, tmp_path)
    row = matrix_row
    slices = {"uesim01": "slice1", "uesim02": "slice1", "uesim03": "slice1"}
    profile, topology, ue_map = _resolved_inputs(row, tmp_path, slices)
    gnb_values, ue_values = _write_values(row, profile, topology, ue_map, tmp_path)
    assert [(leader["device"], size) for leader, _, _, size in ue_values] == [
        ("uesim01", 3)
    ]
    gnb_documents = _helm_render(helm, chart, gnb_values, "oai", "ueransim-gnb")
    gnb_service_name = _assert_gnb_render(row, profile, topology, gnb_documents)
    _assert_ue_releases(
        helm, chart, "oai", profile, ue_map, ue_values, gnb_service_name
    )
