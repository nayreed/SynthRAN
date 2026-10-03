"""Protected physical campaign sequencing and failure boundaries."""

import subprocess
from pathlib import Path

import pytest

from synthran.qualification.campaign import physical as physical_campaign
from synthran.qualification.policy import physical as physical_policy
from synthran.qualification.policy.software import read_record, write_record

SHA = "a" * 40
CONTROL_SHA = "b" * 40


def _patch_source(monkeypatch):
    monkeypatch.setattr(physical_campaign, "assert_source", lambda *_args: None)

    def clone(_source, _sha, destination):
        destination.mkdir(parents=True)
        (destination / "results").mkdir()

    monkeypatch.setattr(physical_campaign, "_clone_source", clone)


def _authority():
    return {
        "schema": physical_policy.AUTHORITY_SNAPSHOT_SCHEMA,
        "status": "ready",
        "minimum_remaining_minutes": 30,
        "pos": {
            "id": "pos-1",
            "owner": "operator",
            "nodes": ["sopnode-f2", "sopnode-f3"],
            "start": "2026-10-02T09:00:00+00:00",
            "end": "2026-10-02T18:00:00+00:00",
        },
        "r2lab": {
            "id": 10,
            "slice_name": "operator",
            "t_from": "2026-10-02T09:00:00+00:00",
            "t_until": "2026-10-02T18:00:00+00:00",
            "start_epoch": 1,
            "end_epoch": 2,
        },
        "remaining_minutes": {"pos": 200, "r2lab": 200, "overlap": 200},
        "remote_mutation_performed": False,
    }


def _discovery():
    return {
        "schema": physical_policy.RESOURCE_DISCOVERY_SCHEMA,
        "status": "matched",
        "placement": {
            "core": "sopnode-f2",
            "ran": "sopnode-f3",
            "broker": "sopnode-f2",
        },
        "required_resources": ["sopnode-f2", "sopnode-f3"],
        "discovered_resources": ["sopnode-f2", "sopnode-f3"],
        "remote_mutation_performed": False,
    }


def _patch_preflight(monkeypatch, events):
    def reject(**kwargs):
        events.append("reject")
        rows = physical_policy.unsupported_rows(kwargs["radio_unit"])
        for row in rows:
            write_record(
                kwargs["campaign_dir"] / "rejections" / f"{row['id']}.json",
                {
                    "schema": physical_campaign.REJECTION_SCHEMA,
                    "status": "expected-reject",
                    "row_id": row["id"],
                    "radio_unit": kwargs["radio_unit"],
                    "target_source_sha": kwargs["target_sha"],
                    "workflow_control_sha": kwargs["workflow_control_sha"],
                    "reason": physical_policy.CANONICAL_REJECTION,
                    "remote_mutation_performed": False,
                },
            )
        return [row["id"] for row in rows]

    def discovery():
        events.append("discover")
        return _discovery()

    def authority(*_args, **_kwargs):
        events.append("authority")
        return _authority()

    monkeypatch.setattr(physical_campaign, "_prove_rejections", reject)
    monkeypatch.setattr(physical_campaign, "discover_resources", discovery)
    monkeypatch.setattr(physical_campaign, "authority_snapshot", authority)


def _fake_run(source: Path, row_id: str, number: int) -> Path:
    run = source / "results" / f"run-{number}-{row_id}"
    run.mkdir(parents=True)
    return run


def test_pre_mutation_order_is_rejections_then_discovery_then_authority(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    source.mkdir()
    live = tmp_path / "live"
    events = []
    _patch_source(monkeypatch)
    _patch_preflight(monkeypatch, events)

    def deploy(source_root, scenario):
        events.append("deploy")
        row_id = scenario.stem
        return 1, _fake_run(source_root, row_id, 0)

    monkeypatch.setattr(physical_campaign, "_invoke_deploy", deploy)
    with pytest.raises(physical_campaign.PhysicalCampaignError):
        physical_campaign.run_campaign(
            source=source,
            live_root=live,
            target_sha=SHA,
            radio_unit="n300",
            mode="debug",
            row_id="oai-oai-r2lab-n300",
            minimum_remaining_minutes=30,
            workflow_control_sha=CONTROL_SHA,
            hosted_ci_run_url="https://example.invalid/ci/1",
        )
    assert events[:4] == ["reject", "discover", "authority", "discover"]
    assert events[4] == "authority"
    assert events[5] == "deploy"
    active = read_record(live / "active.json")
    assert active["status"] == "failed"
    assert active["failure"]["phase"] == "deployment"


def test_pre_accept_failure_does_not_guess_teardown(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    live = tmp_path / "live"
    events = []
    _patch_source(monkeypatch)
    _patch_preflight(monkeypatch, events)

    monkeypatch.setattr(
        physical_campaign,
        "_invoke_deploy",
        lambda source_root, scenario: (
            7,
            _fake_run(source_root, scenario.stem, 0),
        ),
    )
    monkeypatch.setattr(
        physical_campaign,
        "_invoke_teardown",
        lambda *_args: pytest.fail("pre-accept failure must not guess teardown"),
    )
    with pytest.raises(physical_campaign.PhysicalCampaignError):
        physical_campaign.run_campaign(
            source=source,
            live_root=live,
            target_sha=SHA,
            radio_unit="n300",
            mode="debug",
            row_id="oai-oai-r2lab-n300",
            minimum_remaining_minutes=30,
            workflow_control_sha=CONTROL_SHA,
            hosted_ci_run_url="https://example.invalid/ci/1",
        )


def test_accepted_validation_failure_still_runs_bounded_teardown(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    live = tmp_path / "live"
    events = []
    _patch_source(monkeypatch)
    _patch_preflight(monkeypatch, events)

    monkeypatch.setattr(
        physical_campaign,
        "_invoke_deploy",
        lambda source_root, scenario: (
            0,
            _fake_run(source_root, scenario.stem, 0),
        ),
    )

    def validate(*_args, require_teardown=True, **_kwargs):
        if not require_teardown:
            raise ValueError("accepted evidence mismatch")
        return {"status": "validated-and-torn-down"}

    monkeypatch.setattr(physical_campaign, "validate_row", validate)
    teardown_calls = []

    def teardown(_source):
        teardown_calls.append(True)
        return 0

    monkeypatch.setattr(physical_campaign, "_invoke_teardown", teardown)
    with pytest.raises(
        physical_campaign.PhysicalCampaignError, match="accepted-testbed"
    ):
        physical_campaign.run_campaign(
            source=source,
            live_root=live,
            target_sha=SHA,
            radio_unit="n300",
            mode="debug",
            row_id="oai-oai-r2lab-n300",
            minimum_remaining_minutes=30,
            workflow_control_sha=CONTROL_SHA,
            hosted_ci_run_url="https://example.invalid/ci/1",
        )
    assert teardown_calls == [True]


def test_debug_completes_one_row_and_cannot_promote(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    live = tmp_path / "live"
    events = []
    _patch_source(monkeypatch)
    _patch_preflight(monkeypatch, events)
    counter = {"value": 0}

    def deploy(source_root, scenario):
        counter["value"] += 1
        return 0, _fake_run(source_root, scenario.stem, counter["value"])

    monkeypatch.setattr(physical_campaign, "_invoke_deploy", deploy)
    monkeypatch.setattr(physical_campaign, "_invoke_teardown", lambda *_args: 0)
    monkeypatch.setattr(
        physical_campaign,
        "validate_row",
        lambda run, row_id, target_sha, require_teardown=True: {
            "status": (
                "validated-and-torn-down" if require_teardown else "validated-accepted"
            ),
            "row_id": row_id,
        },
    )
    result = physical_campaign.run_campaign(
        source=source,
        live_root=live,
        target_sha=SHA,
        radio_unit="n320",
        mode="debug",
        row_id="open5gs-srsran-r2lab-n320",
        minimum_remaining_minutes=30,
        workflow_control_sha=CONTROL_SHA,
        hosted_ci_run_url="https://example.invalid/ci/1",
    )
    assert result["status"] == "debug-validated"
    assert result["schema"] == physical_campaign.DEBUG_VALIDATION_SCHEMA
    assert counter["value"] == 1
    assert not (live / "active.json").exists()
    campaign = next((live / "campaigns").iterdir())
    assert read_record(campaign / "campaign.json")["status"] == "completed"


def test_qualification_is_six_rows_sequential_and_radio_qualified(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    source.mkdir()
    live = tmp_path / "live"
    events = []
    _patch_source(monkeypatch)
    _patch_preflight(monkeypatch, events)
    counter = {"value": 0}

    def deploy(source_root, scenario):
        counter["value"] += 1
        return 0, _fake_run(source_root, scenario.stem, counter["value"])

    def teardown(source_root):
        write_record(
            source_root / ".synthran/active-deployment.json",
            {"status": "torn-down"},
        )
        return 0

    monkeypatch.setattr(physical_campaign, "_invoke_deploy", deploy)
    monkeypatch.setattr(physical_campaign, "_invoke_teardown", teardown)
    monkeypatch.setattr(
        physical_campaign,
        "validate_row",
        lambda run, row_id, target_sha, require_teardown=True: {
            "status": (
                "validated-and-torn-down" if require_teardown else "validated-accepted"
            ),
            "row_id": row_id,
        },
    )

    def validate_campaign(campaign_dir):
        campaign = read_record(campaign_dir / "campaign.json")
        assert len(campaign["rows"]) == 6
        assert len(campaign["rejections"]) == 3
        return {
            "schema": physical_campaign.CAMPAIGN_SCHEMA,
            "status": "radio-qualified",
            "target_source_sha": SHA,
            "radio_unit": "n300",
            "rows": campaign["rows"],
        }

    monkeypatch.setattr(physical_campaign, "validate_radio_campaign", validate_campaign)
    result = physical_campaign.run_campaign(
        source=source,
        live_root=live,
        target_sha=SHA,
        radio_unit="n300",
        mode="qualification",
        row_id="",
        minimum_remaining_minutes=30,
        workflow_control_sha=CONTROL_SHA,
        hosted_ci_run_url="https://example.invalid/ci/1",
    )
    assert result["status"] == "radio-qualified"
    assert counter["value"] == 6
    assert events.count("discover") == 7
    assert events.count("authority") == 7


def test_row_selection_rejects_debug_without_row_and_cross_radio_before_lock(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    source.mkdir()
    _patch_source(monkeypatch)
    with pytest.raises(ValueError):
        physical_campaign.run_campaign(
            source=source,
            live_root=tmp_path / "live-a",
            target_sha=SHA,
            radio_unit="n300",
            mode="debug",
            row_id="",
            minimum_remaining_minutes=30,
            workflow_control_sha=CONTROL_SHA,
            hosted_ci_run_url="x",
        )
    with pytest.raises(ValueError):
        physical_campaign.run_campaign(
            source=source,
            live_root=tmp_path / "live-b",
            target_sha=SHA,
            radio_unit="n300",
            mode="debug",
            row_id="oai-oai-r2lab-n320",
            minimum_remaining_minutes=30,
            workflow_control_sha=CONTROL_SHA,
            hosted_ci_run_url="x",
        )


def test_unreconciled_failure_blocks_another_campaign(tmp_path):
    root = tmp_path / "live"
    root.mkdir()
    write_record(root / "active.json", {"status": "failed"})
    with pytest.raises(
        physical_campaign.PhysicalCampaignError, match="explicit recovery"
    ):
        with physical_campaign._campaign_lock(root):
            pass


def test_changed_authority_stops_before_deploy(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    live = tmp_path / "live"
    _patch_source(monkeypatch)

    monkeypatch.setattr(
        physical_campaign,
        "_prove_rejections",
        lambda **kwargs: [
            row["id"] for row in physical_policy.unsupported_rows(kwargs["radio_unit"])
        ],
    )
    monkeypatch.setattr(physical_campaign, "discover_resources", lambda: _discovery())

    calls = {"authority": 0}

    def authority(*_args, **_kwargs):
        calls["authority"] += 1
        value = _authority()
        if calls["authority"] == 2:
            value["r2lab"] = dict(value["r2lab"], id=99)
        return value

    monkeypatch.setattr(physical_campaign, "authority_snapshot", authority)
    monkeypatch.setattr(
        physical_campaign,
        "_invoke_deploy",
        lambda *_args: pytest.fail("authority drift must stop before deploy"),
    )

    with pytest.raises(
        physical_campaign.PhysicalCampaignError,
        match="scarce-resource authority changed",
    ):
        physical_campaign.run_campaign(
            source=source,
            live_root=live,
            target_sha=SHA,
            radio_unit="n300",
            mode="debug",
            row_id="oai-oai-r2lab-n300",
            minimum_remaining_minutes=30,
            workflow_control_sha=CONTROL_SHA,
            hosted_ci_run_url="https://example.invalid/ci/1",
        )

    assert calls["authority"] == 2
    active = read_record(live / "active.json")
    assert active["status"] == "failed"
    assert active["failure"]["phase"] == "row-preflight"


def test_source_identity_fails_before_live_workspace_creation(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    live = tmp_path / "live"

    def reject_source(*_args):
        raise ValueError("live qualification requires the exact clean target source")

    monkeypatch.setattr(physical_campaign, "assert_source", reject_source)

    with pytest.raises(ValueError, match="exact clean target source"):
        physical_campaign.run_campaign(
            source=source,
            live_root=live,
            target_sha=SHA,
            radio_unit="n300",
            mode="debug",
            row_id="oai-oai-r2lab-n300",
            minimum_remaining_minutes=30,
            workflow_control_sha=CONTROL_SHA,
            hosted_ci_run_url="https://example.invalid/ci/1",
        )

    assert not live.exists()


def test_production_commands_preserve_authority_and_use_public_entrypoints(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    (source / "results").mkdir(parents=True)
    scenario = tmp_path / "scenario.yml"
    scenario.write_text("deployment: {}\n", encoding="utf-8")
    snapshots = iter([set(), {"run-1"}])
    monkeypatch.setattr(
        physical_campaign, "_result_directories", lambda _source: next(snapshots)
    )

    calls = []

    def run(argv, **kwargs):
        calls.append((list(argv), kwargs.get("cwd")))
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(physical_campaign.subprocess, "run", run)

    rc, result = physical_campaign._invoke_deploy(source, scenario)
    assert rc == 0
    assert result == source / "results/run-1"
    assert calls[0] == (
        ["bash", "deploy.sh", "--config", str(scenario), "--no-input"],
        source,
    )
    assert "--no-reservation" not in calls[0][0]

    teardown_rc = physical_campaign._invoke_teardown(source)
    assert teardown_rc == 0
    assert calls[1] == (
        [
            "bash",
            "teardown.sh",
            "--delete-namespace",
            "--keep-reservations",
        ],
        source,
    )
