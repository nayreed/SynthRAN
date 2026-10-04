"""Per-row source qualification through production resolution entrypoints."""

from __future__ import annotations

import json
from pathlib import Path
import re
import shlex
import tempfile
from unittest.mock import patch

from jinja2 import Environment, StrictUndefined
import pytest
import yaml

from synthran.testbed import candidates
from synthran.qualification import matrix as qualification_matrix
from synthran.testbed import scenario
from synthran.testbed.state import (
    build_manifest,
    build_ue_map,
    interface_matches_pattern,
    resolve_user_plane_targets,
)
from synthran.testbed.inventory import (
    render_inventory,
    resolve_network_profile,
    resolve_topology,
)

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "deployment/group_vars/all/network_profile_default.yaml"
CATALOG = ROOT / "deployment/group_vars/all/ue_catalog.yaml"
TOPOLOGY = ROOT / "deployment/topology.yml"


def _jinja_environment() -> Environment:
    environment = Environment(
        undefined=StrictUndefined,
        keep_trailing_newline=True,
        autoescape=False,
    )
    environment.filters["regex_replace"] = lambda value, pattern, replacement: re.sub(
        pattern, replacement, str(value)
    )
    environment.filters["quote"] = lambda value: shlex.quote(str(value))
    return environment


def _render_template(path: Path, **variables: object) -> str:
    return (
        _jinja_environment()
        .from_string(path.read_text(encoding="utf-8"))
        .render(**variables)
    )


def _selected_slice(profile: dict, name: str) -> dict:
    return next(entry for entry in profile["slices"] if entry["name"] == name)


def _assert_core_source_render(row: dict, profile: dict, topology: dict) -> None:
    core = row["core"]
    if core == "oai":
        rendered = _render_template(
            ROOT / "deployment/roles/5g/oai/config/templates/5g-env.sh.j2",
            plmn=profile["plmn"],
            dnns=profile["dnns"],
            slices=profile["slices"],
            security=profile["security"],
            ues=profile["ues"],
        )
        assert f"MCC={profile['plmn']['mcc']}" in rendered
        assert f"MNC={profile['plmn']['mnc']}" in rendered
        assert f"TAC={profile['plmn']['tac']}" in rendered
        for entry in profile["slices"]:
            assert entry["dnn"] in rendered
            assert entry["ip_prefix"] in rendered
        for ue in profile["ues"].values():
            assert ue["imsi_suffix"] in rendered
        return

    if core == "open5gs":
        template_root = ROOT / "deployment/roles/5g/open5gs/config/templates"
        amf = yaml.safe_load(
            _render_template(
                template_root / "amf-configmap.yaml.j2",
                fiveg=profile,
                synthran_topology=topology,
            )
        )
        amf_cfg = amf["data"]["amfcfg.yaml"]
        assert profile["plmn"]["mcc"] in amf_cfg
        assert profile["plmn"]["mnc"] in amf_cfg
        assert (
            topology["transport"]["endpoints"]["amf_ngap_ip"]
            in amf["data"]["wrapper.sh"]
        )
        for index, entry in enumerate(profile["slices"], 1):
            smf = yaml.safe_load(
                _render_template(
                    template_root / "smf-configmap.yaml.j2",
                    fiveg=profile,
                    smf_name=f"smf{index}",
                    smf_slice=entry["name"],
                )
            )
            assert entry["dnn"] in smf["data"]["smfcfg.yaml"]
            upf = yaml.safe_load(
                _render_template(
                    template_root / "upf-configmap.yaml.j2",
                    upf_name=f"upf{index}",
                    upf_slice_data=entry,
                )
            )
            assert entry["dnn"] in upf["data"]["upfcfg.yaml"]
        subscribers = _render_template(
            template_root / "generate-data-fiveg.py.j2",
            profile=profile,
        )
        compile(subscribers, "rendered-open5gs-subscribers.py", "exec")
        for name, ue in profile["ues"].items():
            assert name in subscribers
            assert ue["imsi_suffix"] in subscribers
        return

    if core == "free5gc":
        rendered = _render_template(
            ROOT
            / "deployment/roles/5g/free5gc/config/templates/free5gc-values-override.yaml.j2",
            profile=profile,
            core_node_name="core-ci",
            ran_node_name="ran-ci",
            nic_interface="eth0",
            synthran_topology=topology,
        )
        values = yaml.safe_load(rendered)
        transport = topology["transport"]["workload_interfaces"]["core"]
        assert values["global"]["n2network"]["masterIf"] == transport["n2"]
        assert values["global"]["n3network"]["masterIf"] == transport["n3"]
        assert (
            values["global"]["amf"]["n2if"]["ipAddress"]
            == topology["transport"]["endpoints"]["amf_ngap_ip"]
        )
        for entry in profile["slices"]:
            assert entry["dnn"] in rendered
            assert entry["ip_prefix"] in rendered
        for ue in profile["ues"].values():
            imsi = (
                f"{profile['plmn']['mcc']}{profile['plmn']['mnc']}{ue['imsi_suffix']}"
            )
            assert imsi in rendered
        return

    raise AssertionError(f"unhandled core renderer: {core}")


def _assert_ueransim_source_render(row: dict, profile: dict, topology: dict) -> None:
    if row["ran"] != "ueransim":
        return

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
        gnb_rendered = _render_template(
            gnb_template,
            profile=profile,
            net=net,
            ran_node_name="ran-ci",
            synthran_topology=topology,
        )
        gnb = yaml.safe_load(gnb_rendered)
        assert gnb["gnb"]["n2if"]["ipAddress"] == net["gnb_ip"]
        assert gnb["gnb"]["n3if"]["ipAddress"] == net["gnb_ip"]
        assert gnb["gnb"]["amf"]["n2if"]["ipAddress"] == net["amf_ip"]
        assert gnb["gnb"]["nodeSelector"]["kubernetes.io/hostname"] == "ran-ci"
        assert gnb["global"]["n3network"]["type"] == "ovs"
        assert (
            gnb["global"]["n3network"]["masterIf"]
            == topology["transport"]["workload_interfaces"]["ran"]["n3"]
        )
        assert gnb["global"]["n3network"]["cidr"] == net["n3_cidr"]

        for name, ue in profile["ues"].items():
            selected_slice = _selected_slice(profile, ue["slice"])
            rendered = _render_template(
                ue_template,
                profile=profile,
                net=net,
                ue_name=name,
                ue_data=ue,
                slice_data=selected_slice,
                ran_node_name="ran-ci",
            )
            values = yaml.safe_load(rendered)
            configuration = values["ue"]["configuration"]
            assert values["ue"]["nodeSelector"]["kubernetes.io/hostname"] == "ran-ci"
            imsi = (
                f"{profile['plmn']['mcc']}{profile['plmn']['mnc']}{ue['imsi_suffix']}"
            )
            assert f"imsi-{imsi}" in configuration
            assert selected_slice["dnn"] in configuration
        return

    if row["core"] == "free5gc":
        template_root = ROOT / "deployment/roles/5g/ueransim/config/templates"
        gnb_rendered = _render_template(
            template_root / "ueransim-gnb-values.yaml.j2",
            profile=profile,
            net=net,
            core_node_name="core-ci",
            ran_node_name="ran-ci",
            nic_interface="eth0",
            synthran_topology=topology,
        )
        gnb = yaml.safe_load(gnb_rendered)
        assert gnb["gnb"]["n3if"]["ipAddress"] == net["n3"]["gnb_ip"]
        assert gnb["gnb"]["amf"]["n2if"]["ipAddress"] == net["n2"]["amf_ip"]
        assert gnb["gnb"]["nodeSelector"]["kubernetes.io/hostname"] == "ran-ci"
        assert gnb["global"]["n3network"]["type"] == "ovs"
        assert (
            gnb["global"]["n3network"]["masterIf"]
            == topology["transport"]["workload_interfaces"]["ran"]["n3"]
        )

        for name, ue in profile["ues"].items():
            selected_slice = _selected_slice(profile, ue["slice"])
            rendered = _render_template(
                template_root / "ueransim-ue-values.yaml.j2",
                profile=profile,
                net=net,
                ue_name=name,
                ue_data=ue,
                slice_data=selected_slice,
                ran_node_name="ran-ci",
            )
            values = yaml.safe_load(rendered)
            configuration = values["ue"]["configuration"]
            assert values["ue"]["nodeSelector"]["kubernetes.io/hostname"] == "ran-ci"
            imsi = (
                f"{profile['plmn']['mcc']}{profile['plmn']['mnc']}{ue['imsi_suffix']}"
            )
            assert f"imsi-{imsi}" in configuration
            assert selected_slice["dnn"] in configuration
        return

    if row["core"] == "open5gs":
        template = ROOT / "deployment/roles/5g/ueransim/config/templates/ue-config.j2"
        for ue in profile["ues"].values():
            selected_slice = _selected_slice(profile, ue["slice"])
            curr_sd = (
                "FFFFFF"
                if str(selected_slice["sd"]).upper() == "EMPTY"
                else str(selected_slice["sd"])
            )
            rendered = _render_template(
                template,
                fiveg=profile,
                ue_data=ue,
                slice_data=selected_slice,
                curr_sd=curr_sd,
                ueransim_open5gs_network=net,
            )
            values = yaml.safe_load(rendered)
            imsi = (
                f"{profile['plmn']['mcc']}{profile['plmn']['mnc']}{ue['imsi_suffix']}"
            )
            assert values["supi"] == f"imsi-{imsi}"
            assert values["sessions"][0]["apn"] == selected_slice["dnn"]
            assert values["gnbSearchList"] == [net["gnb_ip"]]
        return

    raise AssertionError(f"unhandled UERANSIM core renderer: {row['core']}")


def _selected_ues(row: dict, matrix: dict) -> list[str]:
    return list(matrix["ue_contracts"][row["ue_contract"]]["catalog_profiles"])


def _slice_assignments(ues: list[str]) -> dict[str, str]:
    return {
        device: ("slice1" if index % 2 else "slice2")
        for index, device in enumerate(ues, 1)
    }


def _scenario_document(row: dict, matrix: dict) -> dict:
    ues = _selected_ues(row, matrix)
    deployment = {
        "core": row["core"],
        "ran": row["ran"],
        "platform": row["platform"],
        "network_profile": "default",
        "network_profile_file": str(PROFILE),
        "ue_catalog_file": str(CATALOG),
        "topology_file": str(TOPOLOGY),
        "ues": ues,
        "ue_slices": _slice_assignments(ues),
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
    if row["platform"] == "r2lab":
        deployment["ru"] = row["radio_unit"]
        deployment["r2lab_ssh"] = {
            "host": "faraday.inria.fr",
            "username": "qualification-ci",
        }
    return {"deployment": deployment}


def _write_scenario(root: Path, row: dict, matrix: dict) -> Path:
    path = root / f"{row['id']}.yml"
    path.write_text(
        yaml.safe_dump(_scenario_document(row, matrix), sort_keys=False),
        encoding="utf-8",
    )
    return path


def _assert_transport(topology: dict, row: dict) -> None:
    assert topology["namespace"] == row["core"]
    assert topology["contract_version"] == 2
    assert isinstance(topology["network"], dict) and topology["network"]
    transport = topology["transport"]
    assert set(("bridges", "workload_interfaces", "endpoints")) <= set(transport)
    assert set(("n2", "n3", "n4")) <= set(transport["workload_interfaces"]["core"])
    assert set(("n2", "n3")) <= set(transport["workload_interfaces"]["ran"])
    assert transport["endpoints"]
    assert all(
        isinstance(value, str) and value for value in transport["endpoints"].values()
    )


def _assert_ue_identity(
    row: dict,
    matrix: dict,
    profile: dict,
    ue_map: list[dict],
) -> None:
    contract = matrix["ue_contracts"][row["ue_contract"]]
    slice_by_name = {entry["name"]: entry for entry in profile["slices"]}
    assert [entry["device"] for entry in ue_map] == _selected_ues(row, matrix)
    for index, entry in enumerate(ue_map, 1):
        selected = profile["ues"][entry["device"]]
        selected_slice = slice_by_name[selected["slice"]]
        assert entry["imsi"] == (
            f"{profile['plmn']['mcc']}{profile['plmn']['mnc']}{selected['imsi_suffix']}"
        )
        assert entry["dnn"] == selected_slice["dnn"]
        assert entry["sst"] == str(selected_slice["sst"])
        assert entry["sd"] == str(selected_slice["sd"])
        assert entry["user_plane_target"]
        tunnel = entry["tunnel"]
        pattern = contract["interface_pattern"]
        if "{n}" in pattern:
            assert interface_matches_pattern(pattern, tunnel["interface"])
        else:
            assert tunnel["interface"] == pattern.format(index=index)
        if row["platform"] == "rfsim":
            assert tunnel["namespace"] == row["core"]
        else:
            assert tunnel["host"] == entry["device"]
            assert tunnel["mode"] in contract["transport_modes"]


def _assert_inventory(row: dict, inventory: dict, ue_map: list[dict]) -> None:
    children = inventory["all"]["children"]
    assert set(children["core_node"]["hosts"]) == {"core-ci"}
    assert set(children["ran_node"]["hosts"]) == {"ran-ci"}
    assert set(children["broker_node"]["hosts"]) == {"core-ci"}
    if row["platform"] == "r2lab":
        assert set(children["physical_ues"]["children"]) == {"qhats", "qfits"}
        for entry in ue_map:
            device = entry["device"]
            group = "qhats" if device.startswith("qhat") else "qfits"
            assert device in children[group]["hosts"]
            assert children[group]["hosts"][device]["mode"] == entry["tunnel"]["mode"]
    else:
        assert children["physical_ues"]["hosts"] == {}


def _assert_secret_boundary(profile: dict, inventory: dict) -> None:
    public_profile = yaml.safe_dump(scenario.redacted(profile), sort_keys=False)
    public_inventory = yaml.safe_dump(scenario.redacted(inventory), sort_keys=False)
    for key in ("full_key", "opc"):
        secret = str(profile["security"][key])
        assert secret not in public_profile
        assert secret not in public_inventory
    assert "<redacted>" in public_profile


def _assert_supported_row(row: dict, matrix: dict, temporary: Path) -> None:
    source = _write_scenario(temporary, row, matrix)
    resolved = scenario.load_scenario(source, deployment_only=True)
    deployment = resolved["deployment"]
    selected = candidates.deployment_row(
        deployment["core"],
        deployment["ran"],
        deployment["platform"],
        deployment.get("ru"),
    )
    assert selected["id"] == row["id"]

    profile, profile_name = resolve_network_profile(deployment)
    assert profile_name == "default"
    assert set(profile["ues"]) == set(_selected_ues(row, matrix))

    ue_map = build_ue_map(resolved, profile)
    topology = resolve_topology(deployment)
    ue_map = resolve_user_plane_targets(resolved, profile, ue_map, topology)
    manifest = build_manifest(resolved, profile, ue_map, topology)
    selected_deployment = manifest["deployment"]

    assert selected_deployment["core"] == row["core"]
    assert selected_deployment["ran"] == row["ran"]
    assert selected_deployment["platform"] == row["platform"]
    assert selected_deployment["radio_unit"] == row["radio_unit"]
    assert selected_deployment["bridge_enabled"] is True
    assert selected_deployment["topology"] == topology
    assert selected_deployment["network_profile_hash"].startswith("sha256:")
    assert manifest["scenario_hash"].startswith("sha256:")
    assert manifest["deployment_hash"].startswith("sha256:")

    _assert_transport(topology, row)
    _assert_ue_identity(row, matrix, profile, ue_map)

    controller_known_hosts = temporary / "controller-known-hosts"
    faraday_known_hosts = temporary / "faraday-known-hosts"
    controller_known_hosts.touch()
    faraday_known_hosts.touch()
    inventory = render_inventory(
        deployment,
        ue_map,
        controller_known_hosts,
        faraday_known_hosts,
    )
    _assert_inventory(row, inventory, ue_map)
    _assert_secret_boundary(profile, inventory)


def _assert_unsupported_row(row: dict, matrix: dict, temporary: Path) -> None:
    source = _write_scenario(temporary, row, matrix)
    assert row["required_contracts"] == ["pre-mutation-rejection"]
    with (
        patch(
            "synthran.testbed.scenario._normalize_reservation_policy",
            side_effect=AssertionError("reservation normalization must not be reached"),
        ),
        patch(
            "subprocess.run",
            side_effect=AssertionError(
                "remote or mutation command must not be reached"
            ),
        ),
    ):
        with pytest.raises(ValueError, match="UERANSIM cannot drive"):
            scenario.load_scenario(source, deployment_only=True)


def test_canonical_source_resolution(matrix_row):
    matrix = candidates.load_matrix()
    with tempfile.TemporaryDirectory(prefix="synthran-source-row-") as temporary:
        root = Path(temporary)
        if matrix_row["state"] == "unsupported":
            _assert_unsupported_row(matrix_row, matrix, root)
        else:
            _assert_supported_row(matrix_row, matrix, root)


def test_local_owned_render_surfaces(matrix_row):
    if matrix_row["state"] == "unsupported":
        return

    matrix = candidates.load_matrix()
    with tempfile.TemporaryDirectory(prefix="synthran-render-row-") as temporary:
        source = _write_scenario(Path(temporary), matrix_row, matrix)
        resolved = scenario.load_scenario(source, deployment_only=True)
        deployment = resolved["deployment"]
        profile, _ = resolve_network_profile(deployment)
        topology = resolve_topology(deployment)
        _assert_core_source_render(matrix_row, profile, topology)
        _assert_ueransim_source_render(matrix_row, profile, topology)


def test_selected_row_contract_accounting(matrix_row):
    required = set(matrix_row["required_contracts"])
    if matrix_row["state"] == "unsupported":
        assert required == {"pre-mutation-rejection"}
        return
    expected = {
        "scenario",
        "topology",
        "network-profile",
        "deployment-state",
        "subscriber-session",
        "inventory",
        "core-render",
        "ran-render",
        "ue-backend",
        "transport",
        "ansible-syntax",
        "helm-template",
        "resource-identity",
        "cleanup",
        "secret-boundary",
    }
    assert required == expected


def test_github_matrix_rows_round_trip_to_canonical_rows():
    generated = qualification_matrix.github_matrix()["include"]
    canonical = candidates.load_matrix()["rows"]
    assert [entry["id"] for entry in generated] == [row["id"] for row in canonical]
    for entry in generated:
        row = candidates.deployment_row_by_id(entry["id"])
        assert entry["core"] == row["core"]
        assert entry["ran"] == row["ran"]
        assert entry["platform"] == row["platform"]
        assert entry["radio_unit"] == row["radio_unit"]
        assert entry["ue_contract"] == row["ue_contract"]
        if entry["expected"] == "reject":
            assert row["state"] == "unsupported"
            assert not any(
                entry[name]
                for name in (
                    "needs_reference",
                    "needs_open5gs",
                    "needs_free5gc",
                    "needs_ueransim_chart",
                    "needs_srsran_chart",
                    "needs_oai_helper",
                    "needs_oai_charts",
                )
            )


def test_matrix_selector_never_serializes_secrets():
    serialized = json.dumps(
        qualification_matrix.github_matrix(), sort_keys=True
    ).lower()
    for forbidden in ("full_key", "opc", "password", "private_key", "credential"):
        assert forbidden not in serialized
