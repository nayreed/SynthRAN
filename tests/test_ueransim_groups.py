"""UERANSIM UE groups on the OAI core and their observed TUN interfaces."""

import copy

import pytest

from synthran.testbed.inventory import resolve_network_profile
from synthran.testbed.state import (
    UERANSIM_GROUP_LIMIT,
    bindings_match_deployment,
    build_ue_map,
    interface_matches_pattern,
    resolve_user_plane_targets,
    ueransim_groups,
)

SELECTED = ["uesim01", "uesim02", "uesim03"]
TOPOLOGY = {
    "namespace": "oai",
    "transport": {
        "user_plane_probe": {
            "kind": "oai-upf-tun0",
            "session_index": 0,
            "interface": "tun0",
        }
    },
}


def _scenario(core: str, slices: dict[str, str]) -> dict:
    return {
        "deployment": {
            "core": core,
            "ran": "ueransim",
            "platform": "rfsim",
            "network_profile": "default",
            "ues": list(slices),
            "ue_slices": slices,
            "nodes": {"core": "core", "ran": "ran"},
        }
    }


def _ue_map(core: str, slices: dict[str, str]) -> list[dict]:
    scenario = _scenario(core, slices)
    profile, _ = resolve_network_profile(scenario["deployment"])
    ue_map = build_ue_map(scenario, profile)
    return resolve_user_plane_targets(scenario, profile, ue_map, TOPOLOGY)


def _entry(device: str, imsi: int, slice_name: str = "slice1") -> dict:
    return {"device": device, "imsi": f"{imsi:015d}", "slice": slice_name}


def test_consecutive_imsis_on_one_slice_share_one_group_release():
    ue_map = _ue_map("oai", {name: "slice1" for name in SELECTED})
    for member, ue in enumerate(ue_map):
        tunnel = ue["tunnel"]
        assert tunnel["ue_group"] == {
            "release": "ueransim-uesim01",
            "leader": "uesim01",
            "member": member,
            "size": 3,
        }
        assert tunnel["pod_labels"]["app.kubernetes.io/instance"] == "ueransim-uesim01"
        assert "interface" not in tunnel
        assert tunnel["interface_pattern"] == "uesimtun{n}"
        assert tunnel["identity_node"] == f"imsi-{ue['imsi']}"


def test_alternating_slices_keep_one_release_and_tunnel_per_ue():
    slices = {"uesim01": "slice1", "uesim02": "slice2", "uesim03": "slice1"}
    for ue in _ue_map("oai", slices):
        tunnel = ue["tunnel"]
        assert tunnel["ue_group"]["size"] == 1
        assert tunnel["ue_group"]["release"] == f"ueransim-{ue['device']}"
        assert tunnel["interface"] == "uesimtun0"
        assert "interface_pattern" not in tunnel


def test_a_slice_change_splits_the_run():
    slices = {"uesim01": "slice1", "uesim02": "slice1", "uesim03": "slice2"}
    groups = {ue["device"]: ue["tunnel"]["ue_group"] for ue in _ue_map("oai", slices)}
    assert groups["uesim01"]["release"] == groups["uesim02"]["release"]
    assert groups["uesim02"]["size"] == 2
    assert groups["uesim03"] == {
        "release": "ueransim-uesim03",
        "leader": "uesim03",
        "member": 0,
        "size": 1,
    }


@pytest.mark.parametrize("core", ["free5gc", "open5gs"])
def test_other_cores_keep_their_per_ue_releases(core):
    for ue in _ue_map(core, {name: "slice1" for name in SELECTED}):
        assert "ue_group" not in ue["tunnel"]
        assert ue["tunnel"]["interface"] == "uesimtun0"


def test_group_rule_orders_by_imsi_and_splits_gaps():
    entries = [
        _entry("uesim05", 105),
        _entry("uesim01", 101),
        _entry("uesim03", 103),
        _entry("uesim02", 102),
    ]
    groups = ueransim_groups(entries)
    assert {device: group["leader"] for device, group in groups.items()} == {
        "uesim01": "uesim01",
        "uesim02": "uesim01",
        "uesim03": "uesim01",
        "uesim05": "uesim05",
    }
    assert [groups[name]["member"] for name in ("uesim01", "uesim02", "uesim03")] == [
        0,
        1,
        2,
    ]


def test_group_rule_respects_the_ueransim_process_limit():
    entries = [
        _entry(f"uesim{index:04d}", 100000 + index)
        for index in range(UERANSIM_GROUP_LIMIT + 1)
    ]
    groups = ueransim_groups(entries)
    sizes = {group["release"]: group["size"] for group in groups.values()}
    assert sorted(sizes.values()) == [1, UERANSIM_GROUP_LIMIT]


@pytest.mark.parametrize(
    "interface,expected",
    [
        ("uesimtun0", True),
        ("uesimtun17", True),
        ("uesimtun", False),
        ("uesimtun1a", False),
        ("eth0", False),
        (None, False),
    ],
)
def test_interface_pattern_accepts_only_numbered_tunnels(interface, expected):
    assert interface_matches_pattern("uesimtun{n}", interface) is expected


def _bindings(ue_map: list[dict], interfaces: list[str]) -> list[dict]:
    bindings = []
    for ue, interface in zip(ue_map, interfaces):
        address = f"12.1.1.{10 + ue['index']}"
        bindings.append(
            {
                **{
                    key: ue[key]
                    for key in ("device", "index", "imsi", "slice", "sst", "sd", "dnn")
                },
                "namespace": "oai",
                "pod": "ueransim-uesim01-ue-7d9f",
                "interface": interface,
                "address": address,
                "user_plane": {
                    "verified": True,
                    "method": "icmp_echo",
                    "source_interface": interface,
                    "source_address": address,
                    "target_address": ue["user_plane_target"],
                    "target_kind": "oai-upf-tun0",
                    "target_interface": "tun0",
                },
            }
        )
    return bindings


def test_group_bindings_accept_observed_numbered_tunnels():
    ue_map = _ue_map("oai", {name: "slice1" for name in SELECTED})
    deployment = {"platform": "rfsim", "ues": ue_map}
    bindings = _bindings(ue_map, ["uesimtun2", "uesimtun0", "uesimtun1"])
    assert bindings_match_deployment(deployment, bindings)


@pytest.mark.parametrize(
    "interfaces",
    [
        ["uesimtun0", "uesimtun0", "uesimtun1"],
        ["uesimtun0", "eth0", "uesimtun1"],
        ["uesimtun0", "uesimtun1", "oaitun_ue1"],
    ],
)
def test_group_bindings_reject_shared_or_foreign_tunnels(interfaces):
    ue_map = _ue_map("oai", {name: "slice1" for name in SELECTED})
    deployment = {"platform": "rfsim", "ues": ue_map}
    assert not bindings_match_deployment(deployment, _bindings(ue_map, interfaces))


def test_group_binding_user_plane_must_leave_its_own_tunnel():
    ue_map = _ue_map("oai", {name: "slice1" for name in SELECTED})
    deployment = {"platform": "rfsim", "ues": ue_map}
    bindings = _bindings(ue_map, ["uesimtun0", "uesimtun1", "uesimtun2"])
    tampered = copy.deepcopy(bindings)
    tampered[1]["user_plane"]["source_interface"] = "uesimtun2"
    assert bindings_match_deployment(deployment, bindings)
    assert not bindings_match_deployment(deployment, tampered)
