from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest

import pytest
from unittest import mock

from synthran.qualification.evidence import physical as physical_evidence
from synthran.qualification.policy import software as live_policy
from synthran.qualification import baseline as software_baseline


def _document() -> dict:
    return {
        "deployment": {
            "nodes": {
                "core": "sopnode-f2",
                "ran": "sopnode-f3",
                "broker": "sopnode-f2",
            }
        }
    }


def _write(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value) + "\n", encoding="utf-8")


class SoftwareBaselineTests(unittest.TestCase):
    def test_failed_preacceptance_campaign_is_recoverable(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "live"
            campaign_id = "failed-campaign"
            _write(
                root / "active.json",
                {
                    "schema": live_policy.CAMPAIGN_SCHEMA,
                    "status": "failed",
                    "target_source_sha": "c" * 40,
                    "campaign_id": campaign_id,
                    "failure": {"phase": "deployment"},
                },
            )
            _write(
                root / "campaigns" / campaign_id / "campaign.json",
                {
                    "schema": live_policy.CAMPAIGN_SCHEMA,
                    "campaign_id": campaign_id,
                    "target_source_sha": "c" * 40,
                    "status": "failed",
                    "failure": {"phase": "deployment"},
                    "rows": [],
                },
            )

            self.assertEqual(
                software_baseline._recovery_campaign(
                    root, software_baseline.LAYERS["software"]
                ),
                campaign_id,
            )

    def test_accepted_endpoint_blocks_automatic_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "live"
            campaign_id = "failed-campaign"
            _write(
                root / "active.json",
                {
                    "schema": live_policy.CAMPAIGN_SCHEMA,
                    "status": "failed",
                    "target_source_sha": "c" * 40,
                    "campaign_id": campaign_id,
                    "failure": {"phase": "deployment"},
                },
            )
            campaign = root / "campaigns" / campaign_id
            _write(
                campaign / "campaign.json",
                {
                    "schema": live_policy.CAMPAIGN_SCHEMA,
                    "campaign_id": campaign_id,
                    "target_source_sha": "c" * 40,
                    "status": "failed",
                    "failure": {"phase": "deployment"},
                    "rows": [],
                },
            )
            _write(
                campaign / "source/.synthran/active-deployment.json",
                {"status": "accepted"},
            )

            with self.assertRaisesRegex(
                software_baseline.SoftwareBaselineError,
                "accepted deployment authority",
            ):
                software_baseline._recovery_campaign(
                    root, software_baseline.LAYERS["software"]
                )

    @mock.patch("synthran.qualification.baseline._ssh_jammy_ready", return_value=True)
    @mock.patch("synthran.qualification.baseline._allocation_ready", return_value=True)
    @mock.patch("synthran.qualification.baseline.check_coverage")
    @mock.patch(
        "synthran.qualification.baseline.live_scenario", return_value=_document()
    )
    @mock.patch("synthran.qualification.baseline.assert_source")
    def test_healthy_baseline_is_reused_without_fresh_mutation(
        self,
        _assert_source: mock.Mock,
        _live_scenario: mock.Mock,
        check_coverage: mock.Mock,
        allocation_ready: mock.Mock,
        ssh_ready: mock.Mock,
    ) -> None:
        check_coverage.return_value = {
            "id": "6724",
            "owner": "rnayreed",
            "nodes": ["sopnode-f2", "sopnode-f3"],
            "start": "2026-10-02T21:40:00+02:00",
            "end": "2026-10-02T23:40:00+02:00",
            "status": "required-existing",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            evidence = root / "evidence"
            live_root = root / "live"

            with mock.patch("synthran.qualification.baseline._run_fresh") as run_fresh:
                result = software_baseline.execute(
                    source=source,
                    live_root=live_root,
                    target_sha="a" * 40,
                    workflow_control_sha="b" * 40,
                    minimum_remaining_minutes=30,
                    evidence_dir=evidence,
                )

            self.assertEqual(result["status"], "reused-existing")
            run_fresh.assert_not_called()
            self.assertEqual(allocation_ready.call_count, 2)
            self.assertEqual(ssh_ready.call_count, 2)
            self.assertEqual(list(live_root.iterdir()), [live_root / "campaign.lock"])

    @mock.patch("synthran.qualification.baseline._ssh_jammy_ready", return_value=True)
    @mock.patch("synthran.qualification.baseline._allocation_ready", return_value=True)
    @mock.patch("synthran.qualification.baseline.check_coverage")
    @mock.patch(
        "synthran.qualification.baseline.live_scenario", return_value=_document()
    )
    @mock.patch("synthran.qualification.baseline.assert_source")
    def test_failed_campaign_forces_fresh_then_archives_journal(
        self,
        _assert_source: mock.Mock,
        _live_scenario: mock.Mock,
        check_coverage: mock.Mock,
        _allocation_ready: mock.Mock,
        _ssh_ready: mock.Mock,
    ) -> None:
        check_coverage.return_value = {
            "id": "6724",
            "owner": "rnayreed",
            "nodes": ["sopnode-f2", "sopnode-f3"],
            "start": "2026-10-02T21:40:00+02:00",
            "end": "2026-10-02T23:40:00+02:00",
            "status": "required-existing",
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir()
            evidence = root / "evidence"
            live_root = root / "live"
            campaign_id = "failed-campaign"
            _write(
                live_root / "active.json",
                {
                    "schema": live_policy.CAMPAIGN_SCHEMA,
                    "status": "failed",
                    "target_source_sha": "c" * 40,
                    "campaign_id": campaign_id,
                    "failure": {"phase": "deployment"},
                },
            )
            _write(
                live_root / "campaigns" / campaign_id / "campaign.json",
                {
                    "schema": live_policy.CAMPAIGN_SCHEMA,
                    "campaign_id": campaign_id,
                    "target_source_sha": "c" * 40,
                    "status": "failed",
                    "failure": {"phase": "deployment"},
                    "rows": [],
                },
            )

            with mock.patch("synthran.qualification.baseline._run_fresh") as run_fresh:
                result = software_baseline.execute(
                    source=source,
                    live_root=live_root,
                    target_sha="a" * 40,
                    workflow_control_sha="b" * 40,
                    minimum_remaining_minutes=30,
                    evidence_dir=evidence,
                )

            run_fresh.assert_called_once()
            self.assertEqual(result["status"], "fresh-prepared")
            self.assertEqual(result["recovered_campaign_id"], campaign_id)
            self.assertEqual(list(live_root.iterdir()), [live_root / "campaign.lock"])
            archive = Path(result["recovered_campaign_archive"])
            self.assertTrue((archive / "active.json").is_file())
            self.assertTrue((archive / "operator-recovery.json").is_file())
            self.assertTrue((evidence / "baseline-result.json").is_file())


@pytest.fixture
def baseline_runtime(tmp_path, monkeypatch):
    calendar = {"id": "owned", "owner": "operator"}
    monkeypatch.setattr(software_baseline, "assert_source", mock.Mock())
    monkeypatch.setattr(
        software_baseline, "live_scenario", mock.Mock(return_value=_document())
    )
    monkeypatch.setattr(
        software_baseline, "check_coverage", mock.Mock(return_value=calendar)
    )
    monkeypatch.setattr(
        software_baseline, "_allocation_ready", mock.Mock(return_value=True)
    )
    monkeypatch.setattr(
        software_baseline, "_ssh_jammy_ready", mock.Mock(return_value=True)
    )
    fresh = mock.Mock()
    monkeypatch.setattr(software_baseline, "_run_fresh", fresh)
    arguments = {
        "source": tmp_path / "source",
        "live_root": tmp_path / "live",
        "target_sha": "a" * 40,
        "workflow_control_sha": "b" * 40,
        "minimum_remaining_minutes": 30,
        "evidence_dir": tmp_path / "evidence",
    }
    return arguments, fresh


def _failed_campaign(root):
    active = {
        "schema": live_policy.CAMPAIGN_SCHEMA,
        "status": "failed",
        "campaign_id": "failed-campaign",
        "target_source_sha": "c" * 40,
        "failure": {"phase": "deployment"},
    }
    campaign = {**active, "rows": []}
    _write(root / "active.json", active)
    _write(root / "campaigns/failed-campaign/campaign.json", campaign)
    return active, campaign


def test_campaign_stopped_between_rows_is_recovered_and_counted(baseline_runtime):
    arguments, fresh = baseline_runtime
    root = arguments["live_root"]
    active, campaign = _failed_campaign(root)
    failure = {"phase": "recovery", "row_id": "oai-srsran-rfsim"}
    active["failure"] = campaign["failure"] = failure
    campaign["rows"] = [{"row_id": "oai-oai-rfsim", "run_id": "run-1"}]
    _write(root / "active.json", active)
    directory = root / "campaigns/failed-campaign"
    _write(directory / "campaign.json", campaign)
    _write(
        directory / "source/.synthran/active-deployment.json",
        {"status": "torn-down"},
    )

    result = software_baseline.execute(**arguments)

    assert result["recovered_campaign_id"] == "failed-campaign"
    fresh.assert_called_once()
    recovery = json.loads(
        (arguments["evidence_dir"] / "reconciled-failed-campaign.json").read_text()
    )
    assert recovery["completed_rows"] == 1
    assert recovery["accepted_testbed_reached"] is True
    assert recovery["deployment_endpoint_published"] is True
    assert not (root / "active.json").exists()


def test_baseline_holds_campaign_lock_through_fresh_and_archive(
    baseline_runtime, monkeypatch
):
    arguments, fresh = baseline_runtime
    root = arguments["live_root"]
    _failed_campaign(root)

    def assert_locked(*args):
        with pytest.raises(ValueError, match="holds the workspace lock"):
            with live_policy.workspace_lock(root):
                pytest.fail("counted campaign overlapped baseline preparation")

    fresh.side_effect = assert_locked
    archive = software_baseline._archive_failed_campaign

    def archive_locked(*args, **kwargs):
        inode = (root / "campaign.lock").stat().st_ino
        assert_locked()
        result = archive(*args, **kwargs)
        assert (root / "campaign.lock").stat().st_ino == inode
        assert_locked()
        return result

    monkeypatch.setattr(software_baseline, "_archive_failed_campaign", archive_locked)
    result = software_baseline.execute(**arguments)
    fresh.assert_called_once()
    assert Path(result["recovered_campaign_archive"], "active.json").is_file()
    with live_policy.campaign_lock(root):
        pass


def test_busy_workspace_blocks_baseline_before_provider_commands(baseline_runtime):
    arguments, fresh = baseline_runtime
    with live_policy.workspace_lock(arguments["live_root"]):
        with pytest.raises(ValueError, match="holds the workspace lock"):
            software_baseline.execute(**arguments)
    fresh.assert_not_called()
    software_baseline.check_coverage.assert_not_called()


@pytest.mark.parametrize(
    "state", ["missing-active", "dangling-active", "unknown-state", "linked-root"]
)
def test_unreconciled_workspace_blocks_fresh_preparation(baseline_runtime, state):
    arguments, fresh = baseline_runtime
    root = arguments["live_root"]
    if state == "linked-root":
        destination = root.with_name("other")
        destination.mkdir()
        root.symlink_to(destination, target_is_directory=True)
    else:
        _failed_campaign(root)
        (root / "active.json").unlink()
        if state == "dangling-active":
            (root / "active.json").symlink_to(root / "missing")
        if state == "unknown-state":
            (root / "unrecognized").touch()
    software_baseline._allocation_ready.return_value = False
    with pytest.raises((ValueError, software_baseline.SoftwareBaselineError)):
        software_baseline.execute(**arguments)
    fresh.assert_not_called()


@pytest.mark.parametrize(
    "defect",
    [
        "path-traversal",
        "source",
        "failure",
        "schema",
        "rows-journal",
        "owned-endpoint",
        "accepted-endpoint",
    ],
)
def test_inconsistent_or_accepted_recovery_authority_blocks_fresh(
    baseline_runtime, defect
):
    arguments, fresh = baseline_runtime
    root = arguments["live_root"]
    active, campaign = _failed_campaign(root)
    directory = root / "campaigns/failed-campaign"
    if defect == "path-traversal":
        active["campaign_id"] = "../failed-campaign"
        _write(root / "active.json", active)
    elif defect == "source":
        campaign["target_source_sha"] = "d" * 40
    elif defect == "failure":
        campaign["failure"] = {"phase": "teardown"}
    elif defect == "schema":
        campaign.pop("schema")
    elif defect == "rows-journal":
        campaign.pop("rows")
    elif defect == "owned-endpoint":
        _write(
            directory / "source/.synthran/active-deployment.json",
            {"status": "stopping"},
        )
    else:
        _write(
            directory / "source/.synthran/active-deployment.json",
            {"status": "accepted"},
        )
    _write(directory / "campaign.json", campaign)
    with pytest.raises(software_baseline.SoftwareBaselineError):
        software_baseline.execute(**arguments)
    fresh.assert_not_called()
    assert (root / "active.json").exists()


def test_authority_loss_after_fresh_preserves_failed_journal(baseline_runtime):
    arguments, fresh = baseline_runtime
    root = arguments["live_root"]
    _failed_campaign(root)
    calendar = {"id": "owned", "owner": "operator"}
    software_baseline.check_coverage.side_effect = [
        calendar,
        ValueError("reservation identity changed"),
    ]
    with pytest.raises(ValueError, match="identity changed"):
        software_baseline.execute(**arguments)
    fresh.assert_called_once()
    software_baseline.check_coverage.assert_called_with(_document(), previous=calendar)
    assert (root / "active.json").is_file()
    assert not arguments["evidence_dir"].joinpath("baseline-result.json").exists()
    assert not root.parent.joinpath("recovered-live-rfsim").exists()


def test_physical_layer_reconciles_failed_r2lab_campaign(baseline_runtime, monkeypatch):
    arguments, fresh = baseline_runtime
    monkeypatch.setattr(
        software_baseline, "physical_scenario", mock.Mock(return_value=_document())
    )
    root = arguments["live_root"]
    active = {
        "schema": physical_evidence.CAMPAIGN_SCHEMA,
        "status": "failed",
        "campaign_id": "failed-r2lab",
        "target_source_sha": "c" * 40,
        "failure": {"phase": "deployment"},
    }
    _write(root / "active.json", active)
    _write(root / "campaigns/failed-r2lab/campaign.json", {**active, "rows": []})

    result = software_baseline.execute(**arguments, layer="physical")

    fresh.assert_called_once()
    assert result["layer"] == "physical"
    assert result["status"] == "fresh-prepared"
    assert result["recovered_campaign_id"] == "failed-r2lab"
    assert list(root.iterdir()) == [root / "physical.lock"]
    archive = Path(result["recovered_campaign_archive"])
    assert archive.parent == root.parent / "recovered-live-r2lab"
    assert (archive / "active.json").is_file()


def test_physical_layer_refuses_a_software_journal(baseline_runtime, monkeypatch):
    arguments, fresh = baseline_runtime
    monkeypatch.setattr(
        software_baseline, "physical_scenario", mock.Mock(return_value=_document())
    )
    _failed_campaign(arguments["live_root"])
    with pytest.raises(software_baseline.SoftwareBaselineError):
        software_baseline.execute(**arguments, layer="physical")
    fresh.assert_not_called()


if __name__ == "__main__":
    unittest.main()
