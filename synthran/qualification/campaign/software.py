"""Sequential protected SOP/RFSIM software qualification campaign."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, NoReturn

import yaml

from synthran.core.errors import annotate, failure_detail
from synthran.qualification.baseline import restore_fresh_nodes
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
    read_record,
    reservation_changed_message,
    reservation_moves,
    same_reservation,
    software_rows,
    workspace_lock,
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
    export_directories=("rows", "failed-rows", "recoveries"),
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


def start_campaign(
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
    """Open the campaign journal and clone the exact source; rows run separately."""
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
            "last_reservation": initial_reservation,
            "started_at": _now(),
            "planned_rows": [str(row["id"]) for row in rows],
            "row_results": [],
            "rows": [],
        }
        base.open_campaign(live_root, campaign_dir, campaign, SOFTWARE)
        console = _console(campaign)
        console.begin(_facts(campaign, live_root))
        progress = base.Progress("source-clone", console=console)
        console.enter(progress.phase, None)
        try:
            _clone_source(source, target_sha, campaign_dir / "source")
        except Exception as error:
            _stop(live_root, campaign_dir, campaign, progress, error, export_dir)
        return {"campaign_id": campaign_id, "rows": campaign["planned_rows"]}


def run_row(
    *, live_root: Path, row_id: str, export_dir: Path | None = None
) -> dict[str, Any]:
    """Run the next planned row of the active campaign.

    A failed row is recorded and the testbed is returned to a clean state, so
    the next row can still run: a deployment that never published an accepted
    endpoint is cleared by re-imaging the selected nodes, and an accepted one
    has already been torn down. The campaign stops instead when cleanup did not
    finish, the re-image failed, or the row's preflight refused.
    """
    live_root = live_root.expanduser().absolute()
    with workspace_lock(live_root):
        campaign_dir, campaign = _active_campaign(live_root)
        console = _console(campaign)
        planned = campaign["planned_rows"]
        if campaign["status"] == "failed":
            failure = campaign.get("failure", {})
            stopped_at = failure.get("row_id") or failure.get("phase", "start")
            message = (
                f"{row_id} was not run: the campaign stopped at {stopped_at}: "
                f"{failure.get('reason', 'unknown reason')}"
            )
            console.not_run(row_id, message)
            raise SoftwareCampaignError(message)
        interrupted = read_record(live_root / "active.json").get("current_row_id")
        if interrupted or campaign.get("current_run_id"):
            # A row step ended without recording its result, so a deployment
            # may still be live; no row may deploy over it.
            row = str(interrupted or row_id)
            progress = base.Progress("interrupted", row, console=console)
            _stop(
                live_root,
                campaign_dir,
                campaign,
                progress,
                SoftwareCampaignError(
                    f"{row} was interrupted before its result was recorded; "
                    "recover the testbed explicitly"
                ),
                export_dir,
            )
        index = len(campaign["row_results"])
        if row_id not in planned:
            raise SoftwareCampaignError(f"{row_id} is not a row of this campaign")
        if index >= len(planned) or planned[index] != row_id:
            raise SoftwareCampaignError(
                f"{row_id} is out of order; the next row is "
                f"{planned[index] if index < len(planned) else 'none'}"
            )
        row = software_rows("debug", row_id)[0]
        source = campaign_dir / "source"
        target_sha = campaign["target_source_sha"]
        minimum_minutes = campaign["minimum_remaining_minutes"]
        progress = base.Progress("row-preflight", console=console)
        progress.enter("row-preflight", row_id)
        started_at = _now()
        try:
            if index:
                _require_clean_previous(source, campaign["row_results"][-1])
            assert_source(source, target_sha)
            document = live_scenario(row, minimum_minutes)
            reservation = check_coverage(document, campaign["last_reservation"])
            if not same_reservation(campaign["reservation"], reservation):
                raise SoftwareCampaignError(
                    reservation_changed_message(campaign["reservation"], reservation)
                )
            moves = reservation_moves(campaign["last_reservation"], reservation)
            if moves:
                progress.note("POS reservation moved: " + "; ".join(moves))
            campaign["last_reservation"] = reservation
            scenario = _write_scenario(source, row, minimum_minutes)
            write_record(
                live_root / "active.json",
                base.active_record(campaign, SOFTWARE, row_id),
            )
        except Exception as error:
            _stop(live_root, campaign_dir, campaign, progress, error, export_dir)

        try:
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
                    row_id=row_id,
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
        except Exception as error:
            return _record_failed_row(
                live_root=live_root,
                campaign_dir=campaign_dir,
                campaign=campaign,
                progress=progress,
                error=error,
                document=document,
                started_at=started_at,
                export_dir=export_dir,
            )

        result = {
            "row_id": row_id,
            "status": "passed",
            "run_id": campaign["rows"][-1]["run_id"],
            "started_at": started_at,
            "finished_at": _now(),
            "phases": _phases(console, row_id),
        }
        campaign["row_results"].append(result)
        _save(live_root, campaign_dir, campaign, export_dir)
        return result


def finish_campaign(
    *, live_root: Path, export_dir: Path | None = None
) -> dict[str, Any]:
    """Validate a campaign whose rows have all run and release the workspace."""
    live_root = live_root.expanduser().absolute()
    with workspace_lock(live_root):
        campaign_dir, campaign = _active_campaign(live_root)
        console = _console(campaign)
        facts = _facts(campaign, live_root)
        if campaign["status"] == "failed":
            failure = campaign.get("failure", {})
            where = failure.get("row_id") or failure.get("phase", "start")
            detail = f"Stopped at {where}: {failure.get('reason', 'unknown reason')}"
            console.campaign_summary(facts, campaign, "stopped", detail)
            raise SoftwareCampaignError(f"the campaign stopped; {detail}")
        progress = base.Progress("campaign-validation", console=console)
        console.enter(progress.phase, None)
        missing = campaign["planned_rows"][len(campaign["row_results"]) :]
        if missing:
            _stop(
                live_root,
                campaign_dir,
                campaign,
                progress,
                SoftwareCampaignError("rows were not run: " + ", ".join(missing)),
                export_dir,
            )
        failed = [
            f"{result['row_id']} in {result['phase']}: {result['reason']}"
            for result in campaign["row_results"]
            if result["status"] != "passed"
        ]
        if failed:
            # Every row ran and the testbed is clean, so the workspace is
            # released; a campaign with a failed row never qualifies.
            campaign["status"] = ROWS_FAILED
            campaign["completed_at"] = _now()
            write_record(campaign_dir / "campaign.json", campaign)
            _export(campaign_dir, export_dir)
            (live_root / "active.json").unlink()
            message = (
                f"{len(failed)} of {len(campaign['planned_rows'])} rows failed: "
                + "; ".join(failed)
            )
            console.campaign_summary(facts, campaign, ROWS_FAILED, message)
            raise SoftwareCampaignError(message)

        try:
            campaign["status"] = "completed"
            campaign["completed_at"] = _now()
            write_record(campaign_dir / "campaign.json", campaign)
            if campaign["mode"] == "qualification":
                validation = validate_campaign(campaign_dir)
            else:
                retained = campaign_dir / "rows" / campaign["rows"][0]["run_id"]
                validation = {
                    "schema": DEBUG_VALIDATION_SCHEMA,
                    "status": "debug-validated",
                    "target_source_sha": campaign["target_source_sha"],
                    "row": validate_row(
                        retained,
                        campaign["rows"][0]["row_id"],
                        campaign["target_source_sha"],
                        require_teardown=True,
                    ),
                }
            write_record(campaign_dir / "software-validation.json", validation)
            _export(campaign_dir, export_dir)
            (live_root / "active.json").unlink()
        except Exception as error:
            _stop(live_root, campaign_dir, campaign, progress, error, export_dir)
        console.campaign_summary(facts, campaign, str(validation["status"]), "")
        return validation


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
    """Start the campaign, run every planned row and finish it in one process."""
    started = start_campaign(
        source=source,
        live_root=live_root,
        target_sha=target_sha,
        mode=mode,
        row_id=row_id,
        minimum_remaining_minutes=minimum_remaining_minutes,
        workflow_control_sha=workflow_control_sha,
        hosted_ci_run_url=hosted_ci_run_url,
        export_dir=export_dir,
    )
    for planned in started["rows"]:
        try:
            run_row(live_root=live_root, row_id=planned, export_dir=export_dir)
        except SoftwareCampaignError as stopped:
            # Report every row's result, then surface what stopped the campaign.
            try:
                finish_campaign(live_root=live_root, export_dir=export_dir)
            except SoftwareCampaignError:
                pass
            raise stopped
    return finish_campaign(live_root=live_root, export_dir=export_dir)


ROWS_FAILED = "rows-failed"


def _console(campaign: dict[str, Any]) -> Console:
    return Console(
        f"Software campaign {campaign['campaign_id']}",
        tuple(campaign["planned_rows"]),
    )


def _facts(campaign: dict[str, Any], live_root: Path) -> list[tuple[str, str]]:
    return [
        ("Mode", campaign["mode"]),
        ("Target source", campaign["target_source_sha"]),
        (
            "Minimum remaining coverage",
            f"{campaign['minimum_remaining_minutes']} min",
        ),
        ("Live root", str(live_root)),
    ]


def _phases(console: Console, row_id: str) -> list[list[Any]]:
    report = console.reports.get(row_id)
    if report is None:
        return []
    return [[name, round(seconds, 1)] for name, seconds in report.phases]


def _export(campaign_dir: Path, export_dir: Path | None) -> None:
    base.export_campaign(
        campaign_dir,
        export_dir,
        files=SOFTWARE.export_files,
        directories=SOFTWARE.export_directories,
    )


def _save(
    live_root: Path,
    campaign_dir: Path,
    campaign: dict[str, Any],
    export_dir: Path | None,
) -> None:
    write_record(campaign_dir / "campaign.json", campaign)
    write_record(live_root / "active.json", base.active_record(campaign, SOFTWARE))
    _export(campaign_dir, export_dir)


def _active_campaign(live_root: Path) -> tuple[Path, dict[str, Any]]:
    active_path = live_root / "active.json"
    if active_path.is_symlink() or not active_path.is_file():
        raise SoftwareCampaignError("no software campaign is active")
    active = read_record(active_path)
    campaign_id = active.get("campaign_id")
    if (
        active.get("schema") != CAMPAIGN_SCHEMA
        or not isinstance(campaign_id, str)
        or not campaign_id
        or Path(campaign_id).name != campaign_id
        or campaign_id in {".", ".."}
    ):
        raise SoftwareCampaignError("active software journal is invalid")
    campaign_dir = live_root / "campaigns" / campaign_id
    if campaign_dir.is_symlink() or not (campaign_dir / "campaign.json").is_file():
        raise SoftwareCampaignError("active software campaign journal is missing")
    campaign = read_record(campaign_dir / "campaign.json")
    if (
        campaign.get("schema") != CAMPAIGN_SCHEMA
        or campaign.get("campaign_id") != campaign_id
        or campaign.get("target_source_sha") != active.get("target_source_sha")
        or campaign.get("status") != active.get("status")
        or not isinstance(campaign.get("planned_rows"), list)
        or not isinstance(campaign.get("row_results"), list)
    ):
        raise SoftwareCampaignError("active and campaign journals disagree")
    return campaign_dir, campaign


def _require_clean_previous(source: Path, previous: dict[str, Any]) -> None:
    """The previous row must have left no deployment or reader ownership behind."""
    if previous.get("recovery") == FRESH_REIMAGE:
        endpoint = source / ".synthran/active-deployment.json"
        if endpoint.is_symlink() or (
            endpoint.exists() and read_record(endpoint).get("status") != "torn-down"
        ):
            raise SoftwareCampaignError(SOFTWARE.not_torn_down)
        if (source / ".synthran/reader-service-claim.json").exists():
            raise SoftwareCampaignError(SOFTWARE.reader_claim)
        return
    base.require_previous_torn_down(source, SOFTWARE)


FRESH_REIMAGE = "fresh-reimage"


def _record_failed_row(
    *,
    live_root: Path,
    campaign_dir: Path,
    campaign: dict[str, Any],
    progress: base.Progress,
    error: Exception,
    document: dict[str, Any],
    started_at: str,
    export_dir: Path | None,
) -> dict[str, Any]:
    """Record a failed row, clean the testbed and let the next row run."""
    row_id = str(progress.row_id)
    phase = progress.phase
    source = campaign_dir / "source"
    run_id = campaign.get("current_run_id")
    row_status = None
    if isinstance(run_id, str) and run_id:
        record = source / "results" / run_id / "qualification-row.json"
        if record.is_file():
            row_status = read_record(record).get("status")
    endpoint = source / ".synthran/active-deployment.json"
    endpoint_status = (
        read_record(endpoint).get("status")
        if endpoint.is_file() and not endpoint.is_symlink()
        else None
    )
    if (
        endpoint.is_symlink()
        or row_status in {"accepted-testbed", "cleanup-failed"}
        or endpoint_status not in {None, "torn-down"}
    ):
        # An accepted deployment was not cleaned up, so no further row can
        # safely start on this testbed.
        _stop(live_root, campaign_dir, campaign, progress, error, export_dir)
    if row_status == "torn-down" or (row_status is None and endpoint_status):
        # Teardown completed, or deploy refused before replacing the previous
        # row's torn-down endpoint.
        recovery = "torn-down"
    else:
        progress.note(
            f"{row_id} failed in {phase} before acceptance: {error}; "
            "re-imaging the selected nodes before the next row"
        )
        progress.enter("recovery")
        try:
            with progress.section(f"Re-imaging the SOP nodes after {row_id}"):
                restore_fresh_nodes(
                    source,
                    document,
                    campaign["minimum_remaining_minutes"],
                    campaign_dir / "recoveries" / row_id,
                    str(campaign["reservation"].get("owner", "")),
                )
        except Exception as recovery_error:
            _stop(
                live_root,
                campaign_dir,
                campaign,
                progress,
                recovery_error,
                export_dir,
            )
        recovery = FRESH_REIMAGE

    if isinstance(run_id, str) and run_id:
        failed_run = source / "results" / run_id
        retained = campaign_dir / "failed-rows" / run_id
        if failed_run.is_dir() and not retained.exists():
            retained.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(failed_run, retained)
    campaign.pop("current_run_id", None)
    result = {
        "row_id": row_id,
        "status": "failed",
        "phase": phase,
        "reason": str(error),
        "detail": failure_detail(annotate(error, stage=phase)),
        "run_id": run_id if isinstance(run_id, str) else None,
        "recovery": recovery,
        "started_at": started_at,
        "finished_at": _now(),
        "phases": _phases(progress.console, row_id) if progress.console else [],
    }
    campaign["row_results"].append(result)
    _save(live_root, campaign_dir, campaign, export_dir)
    if progress.console is not None:
        progress.console.row_failed(row_id, phase, str(error), recovery)
    return result


def _stop(
    live_root: Path,
    campaign_dir: Path,
    campaign: dict[str, Any],
    progress: base.Progress,
    error: BaseException,
    export_dir: Path | None,
) -> NoReturn:
    """Fence the workspace with the failure; no further row may start."""
    if progress.console is not None:
        progress.console.failed(
            progress.phase, progress.row_id, str(error), summary=False
        )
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
        raise error
    raise SoftwareCampaignError(str(error)) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="synthran qualify software",
        description=(
            "Run one protected canonical SOP/RFSIM campaign using the "
            "production deployment and selected teardown controllers. "
            "--stage start opens the campaign, --stage row runs one planned "
            "row and --stage finish validates it; --stage all does all three."
        ),
    )
    parser.add_argument(
        "--stage", choices=("all", "start", "row", "finish"), default="all"
    )
    parser.add_argument("--source", type=Path)
    parser.add_argument("--live-root", type=Path, required=True)
    parser.add_argument("--target-sha")
    parser.add_argument("--workflow-control-sha")
    parser.add_argument("--hosted-ci-run-url")
    parser.add_argument("--mode", choices=("qualification", "debug"))
    parser.add_argument("--row-id", default="")
    parser.add_argument("--minimum-remaining-minutes", type=int)
    parser.add_argument("--export-dir", type=Path)
    return parser


_START_ARGUMENTS = (
    "source",
    "target_sha",
    "workflow_control_sha",
    "hosted_ci_run_url",
    "mode",
    "minimum_remaining_minutes",
)


def _main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.stage in {"all", "start"}:
        missing = [name for name in _START_ARGUMENTS if getattr(args, name) is None]
        if missing:
            parser.error(
                "--stage "
                + args.stage
                + " requires "
                + ", ".join("--" + name.replace("_", "-") for name in missing)
            )
    if args.stage == "row" and not args.row_id:
        parser.error("--stage row requires --row-id")
    start = {
        "source": args.source,
        "live_root": args.live_root,
        "target_sha": args.target_sha,
        "mode": args.mode,
        "row_id": args.row_id,
        "minimum_remaining_minutes": args.minimum_remaining_minutes,
        "workflow_control_sha": args.workflow_control_sha,
        "hosted_ci_run_url": args.hosted_ci_run_url,
        "export_dir": args.export_dir,
    }
    try:
        if args.stage == "all":
            result = run_campaign(**start)
        elif args.stage == "start":
            result = start_campaign(**start)
        elif args.stage == "row":
            result = run_row(
                live_root=args.live_root,
                row_id=args.row_id,
                export_dir=args.export_dir,
            )
        else:
            result = finish_campaign(
                live_root=args.live_root, export_dir=args.export_dir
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
    return 1 if result.get("status") == "failed" else 0


def main(argv: list[str] | None = None) -> int:
    """Run the command; an expected failure is reported in one line."""
    return run_command(lambda: _main(argv), program="synthran qualify software")


if __name__ == "__main__":
    raise SystemExit(main())
