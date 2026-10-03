"""Sequential protected SOP/R2Lab physical qualification campaign."""

from __future__ import annotations

import argparse
from contextlib import chdir, contextmanager
import datetime as dt
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Iterator

import yaml

from synthran.qualification.controller import fixture_for_row, validate_target_sha
from synthran.core.locks import acquire_exclusive, open_private_lock
from synthran.core.paths import SOURCE_ROOT
from synthran.core.timeutil import utc_now_iso
from synthran.qualification.policy.software import (
    assert_source,
    read_record,
    write_record,
)
from synthran.qualification.evidence.physical import (
    CAMPAIGN_SCHEMA,
    REJECTION_SCHEMA,
    ROW_SCHEMA,
    validate_radio_campaign,
    validate_row,
)
from synthran.qualification.policy.physical import (
    CANONICAL_REJECTION,
    authority_snapshot,
    discover_resources,
    physical_rows,
    physical_scenario,
    unsupported_rows,
)
from synthran.testbed.scenario import load_scenario

DEBUG_VALIDATION_SCHEMA = "synthran/physical-debug-validation/v1"


class PhysicalCampaignError(RuntimeError):
    """The protected physical qualification campaign cannot safely continue."""


_now = utc_now_iso


def _campaign_id(target_sha: str, radio_unit: str, mode: str) -> str:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{stamp}-{target_sha[:12]}-{radio_unit}-{mode}"


def _result_directories(source: Path) -> set[str]:
    root = source / "results"
    if not root.exists():
        return set()
    return {
        path.name for path in root.iterdir() if path.is_dir() and not path.is_symlink()
    }


def _clone_source(source: Path, target_sha: str, destination: Path) -> None:
    if destination.exists() or destination.is_symlink():
        raise PhysicalCampaignError("campaign source destination already exists")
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
        raise PhysicalCampaignError(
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
        raise PhysicalCampaignError(
            "the previous physical row is not terminally torn-down"
        )
    if (source / ".synthran/reader-service-claim.json").exists():
        raise PhysicalCampaignError(
            "reader service ownership remains after physical teardown"
        )


def _assert_idle(root: Path) -> None:
    if root.is_symlink():
        raise PhysicalCampaignError("physical live root cannot be a symlink")
    if (root / "active.json").exists() or (root / "active.json").is_symlink():
        raise PhysicalCampaignError(
            "unreconciled physical campaign requires explicit recovery"
        )
    if not root.exists():
        return
    unknown = {path.name for path in root.iterdir()} - {"physical.lock", "campaigns"}
    if unknown:
        raise PhysicalCampaignError(
            "unrecognized physical live workspace state requires reconciliation"
        )
    campaigns = root / "campaigns"
    if campaigns.is_symlink():
        raise PhysicalCampaignError("physical campaign storage cannot be a symlink")
    if not campaigns.exists():
        return
    for directory in campaigns.iterdir():
        if directory.is_symlink() or not directory.is_dir():
            raise PhysicalCampaignError("unrecognized retained physical campaign state")
        record = read_record(directory / "campaign.json")
        if (
            record.get("schema") != CAMPAIGN_SCHEMA
            or record.get("status") != "completed"
        ):
            raise PhysicalCampaignError(
                "unfinished physical campaign requires explicit recovery"
            )
        endpoint = read_record(directory / "source/.synthran/active-deployment.json")
        if endpoint.get("status") != "torn-down":
            raise PhysicalCampaignError("prior physical deployment is not torn-down")
        if (directory / "source/.synthran/reader-service-claim.json").exists():
            raise PhysicalCampaignError(
                "prior physical reader ownership requires explicit recovery"
            )


@contextmanager
def _campaign_lock(root: Path) -> Iterator[None]:
    if root.is_symlink():
        raise PhysicalCampaignError("physical live root cannot be a symlink")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open_private_lock(root / "physical.lock") as lock:
        try:
            acquire_exclusive(lock)
        except BlockingIOError as error:
            raise PhysicalCampaignError(
                "another physical campaign holds the workspace lock"
            ) from error
        _assert_idle(root)
        yield


def _prove_rejections(
    *,
    campaign_dir: Path,
    radio_unit: str,
    target_sha: str,
    workflow_control_sha: str,
) -> list[str]:
    """Prove unsupported cells locally before any infrastructure inspection/mutation."""
    identifiers: list[str] = []
    for row in unsupported_rows(radio_unit):
        with tempfile.TemporaryDirectory(
            prefix="synthran-physical-qualification-reject-"
        ) as temporary:
            source = Path(temporary) / "scenario.yml"
            source.write_text(
                yaml.safe_dump(fixture_for_row(row), sort_keys=False),
                encoding="utf-8",
            )
            try:
                with chdir(SOURCE_ROOT):
                    load_scenario(source, deployment_only=True)
            except ValueError as error:
                reason = str(error)
            else:
                raise PhysicalCampaignError(
                    f"unsupported physical row was accepted: {row['id']}"
                )
        if reason != CANONICAL_REJECTION:
            raise PhysicalCampaignError(
                f"unsupported row {row['id']} rejected for unexpected reason: {reason}"
            )
        write_record(
            campaign_dir / "rejections" / f"{row['id']}.json",
            {
                "schema": REJECTION_SCHEMA,
                "status": "expected-reject",
                "row_id": row["id"],
                "radio_unit": radio_unit,
                "target_source_sha": target_sha,
                "workflow_control_sha": workflow_control_sha,
                "reason": reason,
                "remote_mutation_performed": False,
                "observed_at": _now(),
            },
        )
        identifiers.append(row["id"])
    if len(identifiers) != 3:
        raise PhysicalCampaignError(
            "physical campaign requires three pre-mutation UERANSIM rejections"
        )
    return identifiers


def _same_discovery(initial: dict[str, Any], current: dict[str, Any]) -> bool:
    keys = ("status", "placement", "required_resources", "discovered_resources")
    return all(current.get(key) == initial.get(key) for key in keys)


def _write_scenario(source: Path, row: dict[str, Any], minimum_minutes: int) -> Path:
    path = source / ".synthran/qualification/physical-scenarios" / f"{row['id']}.yml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(physical_scenario(row, minimum_minutes), sort_keys=False),
        encoding="utf-8",
    )
    return path


def _row_record(
    *,
    row: dict[str, Any],
    run_id: str,
    target_sha: str,
    minimum_minutes: int,
    resource_discovery: dict[str, Any],
    authority: dict[str, Any],
    started_at: str,
    deploy_completed_at: str,
    status: str,
) -> dict[str, Any]:
    return {
        "schema": ROW_SCHEMA,
        "status": status,
        "row_id": row["id"],
        "radio_unit": row["radio_unit"],
        "run_id": run_id,
        "target_source_sha": target_sha,
        "minimum_remaining_minutes": minimum_minutes,
        "resource_discovery": resource_discovery,
        "authority": authority,
        "started_at": started_at,
        "deploy_completed_at": deploy_completed_at,
    }


def _copy_row_evidence(run: Path, campaign: Path) -> Path:
    destination = campaign / "rows" / run.name
    if destination.exists() or destination.is_symlink():
        raise PhysicalCampaignError("retained physical campaign row already exists")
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
    for name in ("campaign.json", "radio-validation.json", "debug-validation.json"):
        source = campaign / name
        if source.is_file():
            shutil.copy2(source, temporary / name)
    for name in ("rows", "rejections"):
        source = campaign / name
        if source.is_dir():
            shutil.copytree(source, temporary / name)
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


def _active_record(
    campaign: dict[str, Any], row_id: str | None = None
) -> dict[str, Any]:
    value = {
        "schema": CAMPAIGN_SCHEMA,
        "status": "running",
        "campaign_id": campaign["campaign_id"],
        "mode": campaign["mode"],
        "radio_unit": campaign["radio_unit"],
        "target_source_sha": campaign["target_source_sha"],
        "completed_rows": len(campaign["rows"]),
    }
    if row_id:
        value["current_row_id"] = row_id
    return value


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
    failure: dict[str, Any] = {"phase": phase, "reason": reason}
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
            "radio_unit": campaign["radio_unit"],
            "target_source_sha": campaign["target_source_sha"],
            "failure": failure,
        },
    )
    _export_campaign(campaign_dir, export_dir)


def run_campaign(
    *,
    source: Path,
    live_root: Path,
    target_sha: str,
    radio_unit: str,
    mode: str,
    row_id: str,
    minimum_remaining_minutes: int,
    workflow_control_sha: str,
    hosted_ci_run_url: str,
    export_dir: Path | None = None,
) -> dict[str, Any]:
    """Run canonical physical rows sequentially through production deploy/teardown."""
    validate_target_sha(target_sha)
    validate_target_sha(workflow_control_sha, "workflow control SHA")
    if type(minimum_remaining_minutes) is not int or minimum_remaining_minutes < 1:
        raise PhysicalCampaignError(
            "minimum remaining coverage must be positive integer minutes"
        )
    minimum_minutes = minimum_remaining_minutes
    rows = physical_rows(radio_unit, mode, row_id)
    source = source.resolve()
    live_root = live_root.expanduser().absolute()
    if (
        live_root == source
        or live_root in source.parents
        or source in live_root.parents
    ):
        raise PhysicalCampaignError(
            "physical live workspace and source checkout cannot overlap"
        )
    assert_source(source, target_sha)

    with _campaign_lock(live_root):
        campaign_id = _campaign_id(target_sha, radio_unit, mode)
        campaign_dir = live_root / "campaigns" / campaign_id
        if campaign_dir.exists() or campaign_dir.is_symlink():
            raise PhysicalCampaignError("physical campaign identifier collision")
        campaign_dir.mkdir(parents=True)
        campaign_source = campaign_dir / "source"
        campaign: dict[str, Any] = {
            "schema": CAMPAIGN_SCHEMA,
            "campaign_id": campaign_id,
            "mode": mode,
            "radio_unit": radio_unit,
            "status": "running",
            "target_source_sha": target_sha,
            "workflow_control_sha": workflow_control_sha,
            "hosted_ci_run_url": hosted_ci_run_url,
            "minimum_remaining_minutes": minimum_minutes,
            "started_at": _now(),
            "rejections": [],
            "rows": [],
        }
        write_record(campaign_dir / "campaign.json", campaign)
        write_record(live_root / "active.json", _active_record(campaign))
        current_row: str | None = None
        phase = "unsupported-rejections"

        try:
            campaign["rejections"] = _prove_rejections(
                campaign_dir=campaign_dir,
                radio_unit=radio_unit,
                target_sha=target_sha,
                workflow_control_sha=workflow_control_sha,
            )

            phase = "resource-discovery"
            initial_discovery = discover_resources()
            campaign["resource_discovery"] = initial_discovery

            phase = "dual-authority"
            first_document = physical_scenario(rows[0], minimum_minutes)
            initial_authority = authority_snapshot(
                first_document,
                minimum_minutes,
                campaign_dir / "preflight/start",
            )
            campaign["authority"] = {
                "pos": initial_authority["pos"],
                "r2lab": initial_authority["r2lab"],
            }
            write_record(campaign_dir / "campaign.json", campaign)

            phase = "source-clone"
            _clone_source(source, target_sha, campaign_source)

            for index, row in enumerate(rows):
                current_row = str(row["id"])
                phase = "row-preflight"
                if index:
                    _require_previous_torn_down(campaign_source)
                assert_source(campaign_source, target_sha)

                discovery = discover_resources()
                if not _same_discovery(initial_discovery, discovery):
                    raise PhysicalCampaignError(
                        "current POS resources/placement changed during the campaign"
                    )

                started_at = _now()
                document = physical_scenario(row, minimum_minutes)
                authority = authority_snapshot(
                    document,
                    minimum_minutes,
                    campaign_dir / "preflight" / current_row,
                    previous=campaign["authority"],
                )
                if (
                    authority["pos"] != campaign["authority"]["pos"]
                    or authority["r2lab"] != campaign["authority"]["r2lab"]
                ):
                    raise PhysicalCampaignError(
                        "scarce-resource authority changed during the campaign"
                    )
                scenario = _write_scenario(campaign_source, row, minimum_minutes)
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
                    row=row,
                    run_id=run.name,
                    target_sha=target_sha,
                    minimum_minutes=minimum_minutes,
                    resource_discovery=discovery,
                    authority=authority,
                    started_at=started_at,
                    deploy_completed_at=deploy_completed_at,
                    status=(
                        "accepted-testbed" if deploy_rc == 0 else "deployment-failed"
                    ),
                )
                write_record(run / "qualification-row.json", record)
                if deploy_rc != 0:
                    raise PhysicalCampaignError(
                        f"production physical deployment failed with status {deploy_rc}"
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
                    accepted_error = error

                phase = "teardown"
                teardown_rc = _invoke_teardown(campaign_source)
                record["teardown_completed_at"] = _now()
                record["status"] = "torn-down" if teardown_rc == 0 else "cleanup-failed"
                write_record(run / "qualification-row.json", record)
                if teardown_rc != 0:
                    raise PhysicalCampaignError(
                        f"selected physical teardown failed with status {teardown_rc}"
                    )
                if accepted_error is not None:
                    raise PhysicalCampaignError(
                        "accepted-testbed physical evidence validation failed: "
                        f"{accepted_error}"
                    )

                phase = "torn-down-evidence"
                validate_row(run, current_row, target_sha, require_teardown=True)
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
                write_record(live_root / "active.json", _active_record(campaign))
                _export_campaign(campaign_dir, export_dir)

            phase = "campaign-validation"
            campaign["status"] = "completed"
            campaign["completed_at"] = _now()
            write_record(campaign_dir / "campaign.json", campaign)
            if mode == "qualification":
                validation = validate_radio_campaign(campaign_dir)
                write_record(campaign_dir / "radio-validation.json", validation)
            else:
                retained = campaign_dir / "rows" / campaign["rows"][0]["run_id"]
                validation = {
                    "schema": DEBUG_VALIDATION_SCHEMA,
                    "status": "debug-validated",
                    "target_source_sha": target_sha,
                    "radio_unit": radio_unit,
                    "row": validate_row(
                        retained,
                        campaign["rows"][0]["row_id"],
                        target_sha,
                        require_teardown=True,
                    ),
                }
                write_record(campaign_dir / "debug-validation.json", validation)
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
            if isinstance(error, PhysicalCampaignError):
                raise
            raise PhysicalCampaignError(str(error)) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m synthran.physical_campaign",
        description=(
            "Run one protected canonical SOP/R2Lab campaign using production "
            "deployment and selected teardown controllers."
        ),
    )
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--live-root", type=Path, required=True)
    parser.add_argument("--target-sha", required=True)
    parser.add_argument("--workflow-control-sha", required=True)
    parser.add_argument("--hosted-ci-run-url", required=True)
    parser.add_argument("--radio-unit", choices=("n300", "n320"), required=True)
    parser.add_argument("--mode", choices=("qualification", "debug"), required=True)
    parser.add_argument("--row-id", default="")
    parser.add_argument("--minimum-remaining-minutes", type=int, required=True)
    parser.add_argument("--export-dir", type=Path)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        result = run_campaign(
            source=args.source,
            live_root=args.live_root,
            target_sha=args.target_sha,
            radio_unit=args.radio_unit,
            mode=args.mode,
            row_id=args.row_id,
            minimum_remaining_minutes=args.minimum_remaining_minutes,
            workflow_control_sha=args.workflow_control_sha,
            hosted_ci_run_url=args.hosted_ci_run_url,
            export_dir=args.export_dir,
        )
    except (
        PhysicalCampaignError,
        ValueError,
        OSError,
        subprocess.SubprocessError,
    ) as error:
        print(f"Physical qualification refused: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
