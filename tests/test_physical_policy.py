"""Physical HIL policy must derive the matrix and fail closed before mutation."""

import copy
import datetime as dt
import json
import subprocess

import pytest
import yaml

from synthran.qualification.policy import physical as physical_policy
from synthran.testbed import scenario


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


def _physical_document():
    row = physical_policy.physical_rows("n300", "debug", "oai-oai-r2lab-n300")[0]
    document = physical_policy.physical_scenario(row, 30)
    document["deployment"]["r2lab_ssh"].update(
        {"username": "slice-ci", "identity_file": "/tmp/id-ci"}
    )
    return document


def test_r2lab_preflight_reuses_existing_helper_without_booking(tmp_path):
    document = _physical_document()
    now = dt.datetime(2026, 10, 2, 14, 7, tzinfo=dt.timezone.utc)
    observed = []

    def run(argv, **kwargs):
        observed.append((argv, kwargs))
        output = tmp_path / "r2lab-preflight.json"
        output.write_text(
            json.dumps(
                {
                    "status": "reused",
                    "policy_mode": "require-existing",
                    "provider_lease": {
                        "id": 91,
                        "slice_name": "slice-ci",
                        "t_from": "2026-10-02T13:00:00+00:00",
                        "t_until": "2026-10-02T16:00:00+00:00",
                        "start_epoch": int(
                            dt.datetime(
                                2026, 10, 2, 13, tzinfo=dt.timezone.utc
                            ).timestamp()
                        ),
                        "end_epoch": int(
                            dt.datetime(
                                2026, 10, 2, 16, tzinfo=dt.timezone.utc
                            ).timestamp()
                        ),
                    },
                }
            )
        )
        return subprocess.CompletedProcess(argv, 0, stdout="verified", stderr="")

    result = physical_policy.check_r2lab_coverage(
        document, 30, tmp_path, runner=run, now=now
    )
    argv, kwargs = observed[0]
    assert "--mode" in argv
    assert argv[argv.index("--mode") + 1] == "require-existing"
    assert "--start" in argv and "--end" in argv
    assert "book" not in argv and "extend" not in argv
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert result["identity"]["id"] == 91
    assert result["remaining_minutes"] >= 30


def test_r2lab_identity_drift_is_rejected(tmp_path):
    document = _physical_document()
    now = dt.datetime(2026, 10, 2, 14, 0, tzinfo=dt.timezone.utc)

    def run(argv, **_kwargs):
        output = tmp_path / "r2lab-preflight.json"
        output.write_text(
            json.dumps(
                {
                    "status": "reused",
                    "policy_mode": "require-existing",
                    "provider_lease": {
                        "id": 92,
                        "slice_name": "slice-ci",
                        "t_from": "2026-10-02T13:00:00+00:00",
                        "t_until": "2026-10-02T16:00:00+00:00",
                        "start_epoch": 1790946000,
                        "end_epoch": 1790956800,
                    },
                }
            )
        )
        return subprocess.CompletedProcess(argv, 0, stdout="", stderr="")

    with pytest.raises(ValueError, match="identity changed"):
        physical_policy.check_r2lab_coverage(
            document,
            30,
            tmp_path,
            previous={
                "id": 91,
                "slice_name": "slice-ci",
                "t_from": "2026-10-02T13:00:00+00:00",
                "t_until": "2026-10-02T16:00:00+00:00",
                "start_epoch": 1790946000,
                "end_epoch": 1790956800,
            },
            runner=run,
            now=now,
        )


def test_dual_authority_overlap_and_drift_are_fail_closed(tmp_path, monkeypatch):
    document = _physical_document()
    now = dt.datetime(2026, 10, 2, 14, 0, tzinfo=dt.timezone.utc)
    pos_record = {
        "id": "44",
        "owner": "ci",
        "nodes": ["sopnode-f2", "sopnode-f3"],
        "start": "2026-10-02T13:00:00+00:00",
        "end": "2026-10-02T15:00:00+00:00",
    }
    monkeypatch.setattr(
        physical_policy,
        "check_coverage",
        lambda _document, previous=None: pos_record,
    )
    monkeypatch.setattr(
        physical_policy,
        "check_r2lab_coverage",
        lambda *_args, **_kwargs: {
            "identity": {
                "id": 91,
                "slice_name": "slice-ci",
                "t_from": "2026-10-02T13:00:00+00:00",
                "t_until": "2026-10-02T16:00:00+00:00",
                "start_epoch": 1790946000,
                "end_epoch": 1790956800,
            },
            "remaining_minutes": 120,
        },
    )
    snapshot = physical_policy.authority_snapshot(document, 30, tmp_path, now=now)
    assert snapshot["status"] == "ready"
    assert snapshot["remaining_minutes"]["overlap"] == 60
    assert snapshot["remote_mutation_performed"] is False

    pos_record["end"] = "2026-10-02T14:10:00+00:00"
    with pytest.raises(ValueError, match="overlap"):
        physical_policy.authority_snapshot(document, 30, tmp_path, now=now)
