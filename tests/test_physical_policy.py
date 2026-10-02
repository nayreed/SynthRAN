"""Physical HIL policy must derive the matrix and fail closed before mutation."""

import copy
import subprocess

import pytest
import yaml

from synthran import physical_policy, scenario


def test_each_radio_selects_six_supported_rows_and_three_rejections():
    for radio in physical_policy.RADIO_UNITS:
        supported = physical_policy.physical_rows(radio, "qualification")
        rejected = physical_policy.unsupported_rows(radio)
        assert len(supported) == 6
        assert len(rejected) == 3
        assert {row["core"] for row in supported} == {"oai", "open5gs", "free5gc"}
        assert {row["ran"] for row in supported} == {"oai", "srsran"}
        assert {row["ran"] for row in rejected} == {"ueransim"}
        assert {row["reason"] for row in rejected} == {
            physical_policy.CANONICAL_REJECTION
        }


@pytest.mark.parametrize(
    "radio,mode,row_id",
    [
        ("n300", "qualification", "oai-oai-r2lab-n300"),
        ("n300", "debug", ""),
        ("n300", "debug", "oai-oai-r2lab-n320"),
        ("rfsim", "qualification", ""),
    ],
)
def test_arbitrary_or_cross_radio_selection_is_rejected(radio, mode, row_id):
    with pytest.raises(ValueError):
        physical_policy.physical_rows(radio, mode, row_id)


def test_physical_scenarios_resolve_through_production_authority(tmp_path):
    policy = physical_policy.load_policy()
    seen_modes = set()
    for radio in physical_policy.RADIO_UNITS:
        for row in physical_policy.physical_rows(radio, "qualification"):
            document = physical_policy.physical_scenario(row, 41, policy)
            path = tmp_path / f"{row['id']}.yml"
            path.write_text(yaml.safe_dump(document))
            deployment = scenario.load_scenario(path, deployment_only=True)[
                "deployment"
            ]
            assert deployment["nodes"] == policy["placement"]
            assert deployment["provider"]["mode"] == "disabled"
            assert deployment["reservation"]["mode"] == "require-existing"
            assert deployment["reservation"]["host_preparation"] == "bootstrap"
            assert deployment["reservation"]["duration_minutes"] == 41
            assert deployment["r2lab_reservation"]["mode"] == "require-existing"
            assert deployment["r2lab_reservation"]["duration_minutes"] == 41
            assert deployment["ru"] == radio
            assert set(deployment["ues"]) == set(
                physical_policy.selected_ues(row, policy)
            )
            modes = physical_policy.selected_transport_modes(row, policy)
            seen_modes.update(modes.values())
            assert set(modes) == set(deployment["ues"])
    assert {"mbim", "qmi"} <= seen_modes


def test_policy_schedules_explicit_mbim_and_qmi_witnesses():
    policy = physical_policy.load_policy()
    n320 = physical_policy.physical_rows("n320", "debug", "oai-oai-r2lab-n320")[0]
    assert physical_policy.selected_ues(n320, policy) == ["qhat01", "qhat03"]
    assert set(physical_policy.selected_transport_modes(n320, policy).values()) == {
        "mbim"
    }
    qmi = physical_policy.physical_rows("n300", "debug", "open5gs-srsran-r2lab-n300")[0]
    assert physical_policy.selected_ues(qmi, policy) == ["qhat20"]
    assert physical_policy.selected_transport_modes(qmi, policy) == {"qhat20": "qmi"}


def test_read_only_discovery_records_only_configured_live_resources():
    policy = physical_policy.load_policy()
    observed = []

    def run(argv, **kwargs):
        observed.append((argv, kwargs))
        return subprocess.CompletedProcess(
            argv,
            0,
            stdout="1 sopnode-f1\n2 sopnode-f2\n3 sopnode-f3\n",
            stderr="",
        )

    result = physical_policy.discover_resources(policy, runner=run)
    assert result["status"] == "matched"
    assert result["remote_mutation_performed"] is False
    assert result["command"] == ["pos", "nodes", "list"]
    assert result["required_resources"] == ["sopnode-f2", "sopnode-f3"]
    assert result["discovered_resources"] == ["sopnode-f2", "sopnode-f3"]
    assert observed[0][0] == ["pos", "nodes", "list"]
    assert observed[0][1]["check"] is False


def test_resource_discovery_fails_closed_when_versioned_placement_is_absent():
    policy = physical_policy.load_policy()

    def run(argv, **_kwargs):
        return subprocess.CompletedProcess(
            argv, 0, stdout="1 sopnode-f1\n2 sopnode-f2\n", stderr=""
        )

    with pytest.raises(ValueError, match="sopnode-f3"):
        physical_policy.discover_resources(policy, runner=run)


def test_resource_discovery_command_cannot_be_changed_to_a_mutation():
    policy = copy.deepcopy(physical_policy.load_policy())
    policy["resource_discovery"]["command"] = ["pos", "nodes", "reset"]
    with pytest.raises(ValueError, match="read-only"):
        physical_policy.discover_resources(policy, runner=lambda *_a, **_k: None)


def test_policy_cannot_duplicate_matrix_dimensions(tmp_path):
    policy = physical_policy.load_policy()
    policy["rows"] = []
    path = tmp_path / "policy.yml"
    path.write_text(yaml.safe_dump(policy))
    with pytest.raises(ValueError, match="must not duplicate matrix"):
        physical_policy.load_policy(path)
