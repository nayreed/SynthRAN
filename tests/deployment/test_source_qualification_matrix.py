"""Per-row source qualification through production resolution entrypoints."""

from __future__ import annotations

import json
from pathlib import Path
import tempfile
from unittest.mock import patch

import pytest
import yaml

from synthran import qualification, scenario
from synthran.deployment_state import (
    build_manifest,
    build_ue_map,
    resolve_user_plane_targets,
)
from synthran.inventory import (
    render_inventory,
    resolve_network_profile,
    resolve_topology,
)

ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "deployment/group_vars/all/network_profile_default.yaml"
CATALOG = ROOT / "deployment/group_vars/all/ue_catalog.yaml"
TOPOLOGY = ROOT / "deployment/topology.yml"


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
        assert tunnel["interface"] == contract["interface_pattern"].format(index=index)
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
    selected = qualification.deployment_row(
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
            "synthran.scenario._normalize_reservation_policy",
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
    matrix = qualification.load_matrix()
    with tempfile.TemporaryDirectory(prefix="synthran-source-row-") as temporary:
        root = Path(temporary)
        if matrix_row["state"] == "unsupported":
            _assert_unsupported_row(matrix_row, matrix, root)
        else:
            _assert_supported_row(matrix_row, matrix, root)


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
    generated = qualification.github_matrix()["include"]
    canonical = qualification.load_matrix()["rows"]
    assert [entry["id"] for entry in generated] == [row["id"] for row in canonical]
    for entry in generated:
        row = qualification.deployment_row_by_id(entry["id"])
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
                    "needs_srsran_chart",
                    "needs_oai_helper",
                )
            )


def test_matrix_selector_never_serializes_secrets():
    serialized = json.dumps(qualification.github_matrix(), sort_keys=True).lower()
    for forbidden in ("full_key", "opc", "password", "private_key", "credential"):
        assert forbidden not in serialized
