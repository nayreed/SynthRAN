from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from synthran import software_baseline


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
                    "status": "failed",
                    "campaign_id": campaign_id,
                    "failure": {"phase": "deployment"},
                },
            )
            _write(
                root / "campaigns" / campaign_id / "campaign.json",
                {"status": "failed", "rows": []},
            )

            self.assertEqual(
                software_baseline._recovery_campaign(root),
                campaign_id,
            )

    def test_accepted_endpoint_blocks_automatic_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "live"
            campaign_id = "failed-campaign"
            _write(
                root / "active.json",
                {
                    "status": "failed",
                    "campaign_id": campaign_id,
                    "failure": {"phase": "deployment"},
                },
            )
            campaign = root / "campaigns" / campaign_id
            _write(campaign / "campaign.json", {"status": "failed", "rows": []})
            _write(
                campaign / "source/.synthran/active-deployment.json",
                {"status": "accepted"},
            )

            with self.assertRaisesRegex(
                software_baseline.SoftwareBaselineError,
                "accepted deployment authority",
            ):
                software_baseline._recovery_campaign(root)

    @mock.patch("synthran.software_baseline._ssh_jammy_ready", return_value=True)
    @mock.patch("synthran.software_baseline._allocation_ready", return_value=True)
    @mock.patch("synthran.software_baseline.check_coverage")
    @mock.patch("synthran.software_baseline.live_scenario", return_value=_document())
    @mock.patch("synthran.software_baseline.assert_source")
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

            with mock.patch("synthran.software_baseline._run_fresh") as run_fresh:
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
            self.assertFalse(live_root.exists())

    @mock.patch("synthran.software_baseline._ssh_jammy_ready", return_value=True)
    @mock.patch("synthran.software_baseline._allocation_ready", return_value=True)
    @mock.patch("synthran.software_baseline.check_coverage")
    @mock.patch("synthran.software_baseline.live_scenario", return_value=_document())
    @mock.patch("synthran.software_baseline.assert_source")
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
                    "status": "failed",
                    "campaign_id": campaign_id,
                    "failure": {"phase": "deployment"},
                },
            )
            _write(
                live_root / "campaigns" / campaign_id / "campaign.json",
                {"status": "failed", "rows": []},
            )

            with mock.patch("synthran.software_baseline._run_fresh") as run_fresh:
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
            self.assertFalse(live_root.exists())
            archive = Path(result["recovered_campaign_archive"])
            self.assertTrue((archive / "active.json").is_file())
            self.assertTrue((archive / "operator-recovery.json").is_file())
            self.assertTrue((evidence / "baseline-result.json").is_file())


if __name__ == "__main__":
    unittest.main()
