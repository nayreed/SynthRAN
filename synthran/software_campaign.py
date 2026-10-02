"""Sequential protected SOP/RFSIM software qualification campaign."""

from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any

import yaml

from .controller_qualification import validate_target_sha
from .live_evidence import validate_campaign, validate_row
from .live_policy import (
    CAMPAIGN_SCHEMA,
    assert_source,
    campaign_lock,
    check_coverage,
    coverage_minutes,
    live_scenario,
    read_record,
    reservation_identity,
    software_rows,
    write_record,
)

ROW_SCHEMA = "synthran/software-row/v1"
DEBUG_VALIDATION_SCHEMA = "synthran/software-debug-validation/v1"


class SoftwareCampaignError(RuntimeError):
    """The protected software qualification campaign cannot safely continue."""


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat()


def _campaign_id(target_sha: str, mode: str) -> str:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{stamp}-{target_sha[:12]}-{mode}"


def _result_directories(source: Path) -> set[str]:
    root = source / "results"
    if not root.exists():
        return set()
    return {
        path.name
        for path in root.iterdir()
        if path.is_dir() and not path.is_symlink()
    }


def _clone_source(source: Path, target_sha: str, destination: Path) -> None:
    if destination.exists() or destination.is_symlink():
        raise SoftwareCampaignError("campaign source destination already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "git",
            "clone",
            "--no-checkout",
            "--no-hardlinks",
            str(source.resolve()),
            str(destination),
        ],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(destination), "checkout", "--detach", target_sha],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(destination), "remote", "remove", "origin"],
        check=True,
    )
    assert_source(destination, target_sha)


def _invoke_deploy(source: Path, scenario: Path) -> tuple[int, Path]:
    before = _result_directories(source)
    completed = subprocess.run(
        ["bash", "deploy.sh", "--config", str(scenario), "--no-input"],
        cwd=source,
        check=False,
    )
    created = _result_directories(source) - before
    if len(created) != 1:
        raise SoftwareCampaignError(
            "production deploy did not create exactly one retained result directory"
        )
    return completed.returncode, source / "results" / created.pop()


def _invoke_teardown(source: Path) -> int:
    return subprocess.run(
        ["bash", "teardown.sh", "--delete-namespace", "--keep-reservations"],
        cwd=source,
        check=False,
    ).returncode


def _require_previous_torn_down(source: Path) -> None:
    endpoint = read_record(source / ".synthran/active-deployment.json")
    if endpoint.get("status") != "torn-down":
        raise SoftwareCampaignError(
            "the previous row is not terminally torn-down; refusing the next row"
        )
    if (source / ".synthran/reader-service-claim.json").exists():
        raise SoftwareCampaignError(
            "reader service ownership remains after teardown; refusing the next row"
        )


def _write_scenario(
    source: Path, row: dict[str, Any], minimum_minutes: int
) -> Path:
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


def _copy_row_evidence(run: Path, campaign: Path) -> Path:
    destination = campaign / "rows" / run.name
    if destination.exists() or destination.is_symlink():
        raise SoftwareCampaignError("retained campaign row already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(run, destination)
    return destination


def _export_campaign(campaign: Path, destination: Path | None) -> None:
    if destination is None:
        return
    destination = destination.resolve()
    temporary = destination.with_name(destination.name + ".tmp")
    if temporary.exists() or temporary.is_symlink():
        if temporary.is_dir() and not temporary.is_symlink():
            shutil.rmtree(temporary)
        else:
            temporary.unlink()
    temporary.mkdir(parents=True)
    for name in ("campaign.json", "software-validation.json"):
        source = campaign / name
        if source.is_file():
            shutil.copy2(source, temporary / name)
    rows = campaign / "rows"
    if rows.is_dir():
        shutil.copytree(rows, temporary / "rows")
    current_run = read_record(campaign / "campaign.json").get("current_run_id")
    if isinstance(current_run, str) and current_run:
        failure_run = campaign / "source" / "results" / current_run
        if failure_run.is_dir():
            failure_root = temporary / "failure-row"
            failure_root.mkdir()
            shutil.copytree(failure_run, failure_root / current_run)
    if destination.exists() or destination.is_symlink():
        if destination.is_dir() and not destination.is_symlink():
            shutil.rmtree(destination)
        else:
            destination.unlink()
    temporary.replace(destination)


def _fail_campaign(
    *,
    root: Path,
    campaign_dir: Path,
    campaign: dict[str, Any],
    phase: str,
    reason: str,
    row_id: str | None,
    export_dir: Path | None,
) -> None:
    failure = {"phase": phase, "reason": reason}
    if row_id:
        failure["row_id"] = row_id
    campaign["status"] = "failed"
    campaign["failed_at"] = _now()
    campaign["failure"] = failure
    write_record(campaign_dir / "campaign.json", campaign)
    write_record(
        root / "active.json",
        {
            "schema": CAMPAIGN_SCHEMA,
            "status": "failed",
            "campaign_id": campaign["campaign_id"],
            "target_source_sha": campaign["target_source_sha"],
            "failure": failure,
        },
    )
    _export_campaign(campaign_dir, export_dir)


def _active_record(
    campaign: dict[str, Any], row_id: str | None = None
) -> dict[str, Any]:
    value = {
        "schema": CAMPAIGN_SCHEMA,
        "status": "running",
        "campaign_id": campaign["campaign_id"],
        "mode": campaign["mode"],
        "target_source_sha": campaign["target_source_sha"],
        "completed_rows": len(campaign["rows"]),
    }
    if row_id:
        value["current_row_id"] = row_id
    return value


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
    if (
        live_root == source
        or live_root in source.parents
        or source in live_root.parents
    ):
        raise SoftwareCampaignError(
            "live workspace and source checkout cannot overlap"
        )
    assert_source(source, target_sha)

    with campaign_lock(live_root):
        first_document = live_scenario(rows[0], minimum_minutes)
        initial_reservation = check_coverage(first_document)
        campaign_id = _campaign_id(target_sha, mode)
        campaign_dir = live_root / "campaigns" / campaign_id
        if campaign_dir.exists() or campaign_dir.is_symlink():
            raise SoftwareCampaignError("campaign identifier collision")
        campaign_dir.mkdir(parents=True)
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
        write_record(campaign_dir / "campaign.json", campaign)
        write_record(live_root / "active.json", _active_record(campaign))
        current_row: str | None = None
        phase = "source-clone"

        try:
            _clone_source(source, target_sha, campaign_source)
            previous_reservation = initial_reservation

            for index, row in enumerate(rows):
                current_row = str(row["id"])
                phase = "row-preflight"
                if index:
                    _require_previous_torn_down(campaign_source)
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
                scenario = _write_scenario(
                    campaign_source, row, minimum_minutes
                )
                write_record(
                    live_root / "active.json",
                    _active_record(campaign, current_row),
                )

                phase = "deployment"
                deploy_rc, run = _invoke_deploy(campaign_source, scenario)
                deploy_completed_at = _now()
                campaign["current_run_id"] = run.name
                write_record(campaign_dir / "campaign.json", campaign)
                record = _row_record(
                    row_id=current_row,
                    run_id=run.name,
                    target_sha=target_sha,
                    minimum_minutes=minimum_minutes,
                    reservation=reservation,
                    started_at=started_at,
                    deploy_completed_at=deploy_completed_at,
                    status=(
                        "accepted-testbed"
                        if deploy_rc == 0
                        else "deployment-failed"
                    ),
                )
                write_record(run / "qualification-row.json", record)
                if deploy_rc != 0:
                    raise SoftwareCampaignError(
                        f"production deployment failed with status {deploy_rc}"
                    )

                phase = "accepted-evidence"
                accepted_error: Exception | None = None
                try:
                    validate_row(
                        run,
                        current_row,
                        target_sha,
                        require_teardown=False,
                    )
                except Exception as error:
                    # A zero controller status means accepted-testbed was published.
                    # Cleanup still has to run before this evidence failure is raised.
                    accepted_error = error

                phase = "teardown"
                teardown_rc = _invoke_teardown(campaign_source)
                record["teardown_completed_at"] = _now()
                record["status"] = (
                    "torn-down" if teardown_rc == 0 else "cleanup-failed"
                )
                write_record(run / "qualification-row.json", record)
                if teardown_rc != 0:
                    raise SoftwareCampaignError(
                        "selected production teardown failed "
                        f"with status {teardown_rc}"
                    )
                if accepted_error is not None:
                    raise SoftwareCampaignError(
                        "accepted-testbed evidence validation failed: "
                        f"{accepted_error}"
                    )

                phase = "torn-down-evidence"
                validate_row(
                    run, current_row, target_sha, require_teardown=True
                )
                retained = _copy_row_evidence(run, campaign_dir)
                validate_row(
                    retained,
                    current_row,
                    target_sha,
                    require_teardown=True,
                )
                campaign["rows"].append(
                    {
                        "row_id": current_row,
                        "run_id": run.name,
                    }
                )
                campaign.pop("current_run_id", None)
                write_record(campaign_dir / "campaign.json", campaign)
                write_record(
                    live_root / "active.json",
                    _active_record(campaign),
                )
                _export_campaign(campaign_dir, export_dir)

            phase = "campaign-validation"
            campaign["status"] = "completed"
            campaign["completed_at"] = _now()
            write_record(campaign_dir / "campaign.json", campaign)
            if mode == "qualification":
                validation = validate_campaign(campaign_dir)
            else:
                retained = (
                    campaign_dir
                    / "rows"
                    / campaign["rows"][0]["run_id"]
                )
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
            write_record(
                campaign_dir / "software-validation.json", validation
            )
            _export_campaign(campaign_dir, export_dir)
            (live_root / "active.json").unlink()
            return validation
        except Exception as error:
            _fail_campaign(
                root=live_root,
                campaign_dir=campaign_dir,
                campaign=campaign,
                phase=phase,
                reason=str(error),
                row_id=current_row,
                export_dir=export_dir,
            )
            if isinstance(error, SoftwareCampaignError):
                raise
            raise SoftwareCampaignError(str(error)) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m synthran.software_campaign",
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
    parser.add_argument(
        "--minimum-remaining-minutes", type=int, required=True
    )
    parser.add_argument("--export-dir", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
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


if __name__ == "__main__":
    raise SystemExit(main())
