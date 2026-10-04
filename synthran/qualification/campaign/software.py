"""Sequential protected SOP/RFSIM software qualification campaign."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import yaml

from synthran.qualification.campaign import base
from synthran.qualification.campaign.console import Console
from synthran.qualification.controller import validate_target_sha
from synthran.core.timeutil import utc_now_iso
from synthran.qualification.evidence.software import validate_campaign, validate_row
from synthran.qualification.policy.software import (
    CAMPAIGN_SCHEMA,
    assert_source,
    campaign_lock,
    check_coverage,
    coverage_minutes,
    live_scenario,
    reservation_identity,
    software_rows,
    write_record,
)
from synthran.core.errors import SynthranError
from synthran.core.errors import run_command

ROW_SCHEMA = "synthran/software-row/v1"
DEBUG_VALIDATION_SCHEMA = "synthran/software-debug-validation/v1"


class SoftwareCampaignError(RuntimeError, SynthranError):
    """The protected software qualification campaign cannot safely continue."""


_now = utc_now_iso
SOFTWARE = base.CampaignKind(
    error=SoftwareCampaignError,
    schema=CAMPAIGN_SCHEMA,
    identity=(),
    export_files=("campaign.json", "software-validation.json"),
    export_directories=("rows",),
    overlap="live workspace and source checkout cannot overlap",
    collision="campaign identifier collision",
    not_torn_down=(
        "the previous row is not terminally torn-down; refusing the next row"
    ),
    reader_claim=(
        "reader service ownership remains after teardown; refusing the next row"
    ),
    row_exists="retained campaign row already exists",
    deploy_failed="production deployment failed with status {status}",
    teardown_failed="selected production teardown failed with status {status}",
    accepted_invalid="accepted-testbed evidence validation failed: {error}",
)
_result_directories = base.result_directories


def _campaign_id(target_sha: str, mode: str) -> str:
    return base.campaign_id(target_sha, mode)


def _clone_source(source: Path, target_sha: str, destination: Path) -> None:
    base.clone_source(
        source, target_sha, destination, kind=SOFTWARE, verify=assert_source
    )


def _invoke_deploy(source: Path, scenario: Path) -> tuple[int, Path]:
    return base.invoke_deploy(
        source, scenario, kind=SOFTWARE, directories=_result_directories
    )


def _invoke_teardown(source: Path) -> int:
    return base.invoke_teardown(source)


def _write_scenario(source: Path, row: dict[str, Any], minimum_minutes: int) -> Path:
    path = source / ".synthran/qualification/scenarios" / f"{row['id']}.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(live_scenario(row, minimum_minutes), sort_keys=False),
        encoding="utf-8",
    )
    return path


def _row_record(
    *,
    row_id: str,
    run_id: str,
    target_sha: str,
    minimum_minutes: int,
    reservation: dict[str, Any],
    started_at: str,
    deploy_completed_at: str,
    status: str,
) -> dict[str, Any]:
    return {
        "schema": ROW_SCHEMA,
        "status": status,
        "row_id": row_id,
        "run_id": run_id,
        "target_source_sha": target_sha,
        "minimum_remaining_minutes": minimum_minutes,
        "reservation": reservation,
        "started_at": started_at,
        "deploy_completed_at": deploy_completed_at,
    }


def run_campaign(
    *,
    source: Path,
    live_root: Path,
    target_sha: str,
    mode: str,
    row_id: str,
    minimum_remaining_minutes: int,
    workflow_control_sha: str,
    hosted_ci_run_url: str,
    export_dir: Path | None = None,
) -> dict[str, Any]:
    """Run canonical software rows sequentially through production deploy/teardown."""
    validate_target_sha(target_sha)
    validate_target_sha(workflow_control_sha)
    minimum_minutes = coverage_minutes(minimum_remaining_minutes)
    rows = software_rows(mode, row_id)
    source = source.resolve()
    live_root = live_root.expanduser().absolute()
    base.require_separate_workspace(source, live_root, SOFTWARE)
    assert_source(source, target_sha)

    with campaign_lock(live_root):
        first_document = live_scenario(rows[0], minimum_minutes)
        initial_reservation = check_coverage(first_document)
        campaign_id = _campaign_id(target_sha, mode)
        campaign_dir = live_root / "campaigns" / campaign_id
        campaign_source = campaign_dir / "source"
        campaign: dict[str, Any] = {
            "schema": CAMPAIGN_SCHEMA,
            "campaign_id": campaign_id,
            "mode": mode,
            "status": "running",
            "target_source_sha": target_sha,
            "workflow_control_sha": workflow_control_sha,
            "hosted_ci_run_url": hosted_ci_run_url,
            "minimum_remaining_minutes": minimum_minutes,
            "reservation": initial_reservation,
            "started_at": _now(),
            "rows": [],
        }
        base.open_campaign(live_root, campaign_dir, campaign, SOFTWARE)
        console = Console(
            f"Software campaign {campaign_id}",
            tuple(str(row["id"]) for row in rows),
        )
        console.begin(
            [
                ("Mode", mode),
                ("Target source", target_sha),
                ("Minimum remaining coverage", f"{minimum_minutes} min"),
                ("Live root", str(live_root)),
            ]
        )
        progress = base.Progress("source-clone", console=console)
        console.enter(progress.phase, None)

        try:
            _clone_source(source, target_sha, campaign_source)
            previous_reservation = initial_reservation

            for index, row in enumerate(rows):
                current_row = str(row["id"])
                progress.enter("row-preflight", current_row)
                if index:
                    base.require_previous_torn_down(campaign_source, SOFTWARE)
                assert_source(campaign_source, target_sha)
                started_at = _now()
                document = live_scenario(row, minimum_minutes)
                reservation = check_coverage(document, previous_reservation)
                if reservation_identity(reservation) != reservation_identity(
                    initial_reservation
                ):
                    raise SoftwareCampaignError(
                        "operator reservation identity changed during the campaign"
                    )
                previous_reservation = reservation
                scenario = _write_scenario(campaign_source, row, minimum_minutes)
                write_record(
                    live_root / "active.json",
                    base.active_record(campaign, SOFTWARE, current_row),
                )
                base.run_deployed_row(
                    progress=progress,
                    kind=SOFTWARE,
                    live_root=live_root,
                    campaign_dir=campaign_dir,
                    campaign=campaign,
                    export_dir=export_dir,
                    target_sha=target_sha,
                    scenario=scenario,
                    row_record=lambda run_id, deployed, status: _row_record(
                        row_id=current_row,
                        run_id=run_id,
                        target_sha=target_sha,
                        minimum_minutes=minimum_minutes,
                        reservation=reservation,
                        started_at=started_at,
                        deploy_completed_at=deployed,
                        status=status,
                    ),
                    deploy=_invoke_deploy,
                    teardown=_invoke_teardown,
                    validate_row=validate_row,
                )

            progress.enter("campaign-validation")
            campaign["status"] = "completed"
            campaign["completed_at"] = _now()
            write_record(campaign_dir / "campaign.json", campaign)
            if mode == "qualification":
                validation = validate_campaign(campaign_dir)
            else:
                retained = campaign_dir / "rows" / campaign["rows"][0]["run_id"]
                validation = {
                    "schema": DEBUG_VALIDATION_SCHEMA,
                    "status": "debug-validated",
                    "target_source_sha": target_sha,
                    "row": validate_row(
                        retained,
                        campaign["rows"][0]["row_id"],
                        target_sha,
                        require_teardown=True,
                    ),
                }
            write_record(campaign_dir / "software-validation.json", validation)
            base.export_campaign(
                campaign_dir,
                export_dir,
                files=SOFTWARE.export_files,
                directories=SOFTWARE.export_directories,
            )
            (live_root / "active.json").unlink()
            console.completed(validation)
            return validation
        except Exception as error:
            console.failed(progress.phase, progress.row_id, str(error))
            base.fail_campaign(
                root=live_root,
                campaign_dir=campaign_dir,
                campaign=campaign,
                phase=progress.phase,
                reason=str(error),
                row_id=progress.row_id,
                export_dir=export_dir,
                kind=SOFTWARE,
                error=error,
            )
            if isinstance(error, SoftwareCampaignError):
                raise
            raise SoftwareCampaignError(str(error)) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="synthran qualify software",
        description=(
            "Run one protected canonical SOP/RFSIM campaign using the "
            "production deployment and selected teardown controllers."
        ),
    )
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--live-root", type=Path, required=True)
    parser.add_argument("--target-sha", required=True)
    parser.add_argument("--workflow-control-sha", required=True)
    parser.add_argument("--hosted-ci-run-url", required=True)
    parser.add_argument(
        "--mode",
        choices=("qualification", "debug"),
        required=True,
    )
    parser.add_argument("--row-id", default="")
    parser.add_argument("--minimum-remaining-minutes", type=int, required=True)
    parser.add_argument("--export-dir", type=Path)
    return parser


def _main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = run_campaign(
            source=args.source,
            live_root=args.live_root,
            target_sha=args.target_sha,
            mode=args.mode,
            row_id=args.row_id,
            minimum_remaining_minutes=args.minimum_remaining_minutes,
            workflow_control_sha=args.workflow_control_sha,
            hosted_ci_run_url=args.hosted_ci_run_url,
            export_dir=args.export_dir,
        )
    except (
        SoftwareCampaignError,
        ValueError,
        OSError,
        subprocess.SubprocessError,
    ) as error:
        print(f"Software qualification refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Run the command; an expected failure is reported in one line."""
    return run_command(lambda: _main(argv), program="synthran qualify software")


if __name__ == "__main__":
    raise SystemExit(main())
