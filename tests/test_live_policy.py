"""Software campaign inputs must fail closed before infrastructure mutation."""

import copy
import datetime as dt
import json
from unittest.mock import patch

import pytest
import yaml

from synthran import live_policy, scenario


def test_all_live_fixtures_resolve_through_production(tmp_path):
    rows = live_policy.software_rows("qualification")
    assert len(rows) == 9
    for row in rows:
        document = live_policy.live_scenario(row, 37)
        path = tmp_path / (row["id"] + ".yml")
        path.write_text(yaml.safe_dump(document))
        deployment = scenario.load_scenario(path, deployment_only=True)["deployment"]
        assert deployment["reservation"]["mode"] == "require-existing"
        assert deployment["reservation"]["host_preparation"] == "bootstrap"
        assert deployment["reservation"]["duration_minutes"] == 37
        assert deployment["r2lab_reservation"]["mode"] == "disabled"
        assert deployment["provider"]["mode"] == "disabled"
        assert deployment["nodes"] == {
            "core": "sopnode-f2",
            "ran": "sopnode-f3",
            "broker": "sopnode-f2",
        }


@pytest.mark.parametrize(
    "mode,row",
    [
        ("qualification", "oai-oai-rfsim"),
        ("debug", ""),
        ("debug", "oai-oai-r2lab-n320"),
        ("anything", ""),
    ],
)
def test_invalid_selection_is_rejected(mode, row):
    with pytest.raises(ValueError):
        live_policy.software_rows(mode, row)


@pytest.mark.parametrize("minutes", [0, -1, True, 1.5, "30"])
def test_explicit_positive_coverage_required(minutes):
    with pytest.raises(ValueError):
        live_policy.coverage_minutes(minutes)


def test_row_cannot_override_canonical_implementation():
    row = copy.deepcopy(live_policy.software_rows("qualification")[0])
    row["core"] = "free5gc"
    with pytest.raises(ValueError):
        live_policy.live_scenario(row, 10)


def test_coverage_reuses_production_read_only_calendar_owner(monkeypatch):
    monkeypatch.setenv("USER", "operator")
    now = dt.datetime.now(dt.timezone.utc)
    event = {
        "id": "owned",
        "owner": "operator",
        "nodes": ["sopnode-f2", "sopnode-f3"],
        "start_date": (now - dt.timedelta(hours=1)).isoformat(),
        "end_date": (now + dt.timedelta(hours=1)).isoformat(),
    }
    commands = []

    def run(argv, **kwargs):
        commands.append(argv)
        assert argv == ["pos", "calendar", "list", "--json"]
        from subprocess import CompletedProcess

        return CompletedProcess(argv, 0, json.dumps([event]), "")

    document = live_policy.live_scenario(
        live_policy.software_rows("qualification")[0], 10
    )
    with patch("synthran.reservation.run", side_effect=run):
        authority = live_policy.check_coverage(document)
        assert authority["status"] == "required-existing"
        live_policy.check_coverage(document, authority)
        with pytest.raises(ValueError, match="identity changed"):
            live_policy.check_coverage(document, {**authority, "id": "other"})
        event["owner"] = "somebody-else"
        with pytest.raises(live_policy.reservation.ReservationError):
            live_policy.check_coverage(document)
    assert len(commands) == 4


@pytest.mark.parametrize(
    "status",
    [
        "running",
        "failed",
        "accepted-testbed",
        "stopping",
        "cleanup-failed",
        "invalidated",
    ],
)
def test_unresolved_journal_blocks_even_without_endpoint(tmp_path, status):
    live_policy.write_record(tmp_path / "active.json", {"status": status})
    with pytest.raises(ValueError, match="unreconciled"):
        with live_policy.campaign_lock(tmp_path):
            pytest.fail("must not enter live boundary")


def test_retained_failure_cannot_be_bypassed_by_deleting_active_marker(tmp_path):
    live_policy.write_record(
        tmp_path / "campaigns/one/campaign.json",
        {"schema": live_policy.CAMPAIGN_SCHEMA, "status": "failed"},
    )
    with pytest.raises(ValueError, match="unfinished"):
        live_policy.assert_idle(tmp_path)


def test_lock_rejects_overlap_and_keeps_state(tmp_path):
    with live_policy.campaign_lock(tmp_path):
        with pytest.raises(ValueError, match="holds"):
            with live_policy.campaign_lock(tmp_path):
                pytest.fail("second campaign acquired lock")
    assert (tmp_path / "campaign.lock").exists()


def test_unknown_state_and_symlinks_fail_closed(tmp_path):
    (tmp_path / ".synthran").mkdir()
    with pytest.raises(ValueError, match="unrecognized"):
        live_policy.assert_idle(tmp_path)
    link = tmp_path / "elsewhere"
    link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        live_policy.assert_idle(link)


def test_exact_source_rejects_wrong_sha_and_dirty_tree(tmp_path):
    from subprocess import run

    run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-m",
            "base",
        ],
        check=True,
        capture_output=True,
    )
    sha = run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    live_policy.assert_source(tmp_path, sha)
    with pytest.raises(ValueError):
        live_policy.assert_source(tmp_path, "0" * 40)
    (tmp_path / "untracked").touch()
    with pytest.raises(ValueError):
        live_policy.assert_source(tmp_path, sha)
