"""Sequential protected SOP/R2Lab physical qualification campaign."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from typing import Any, Iterator

import yaml

from synthran.qualification.campaign import base
from synthran.qualification.campaign.console import Console
from synthran.qualification.controller import fixture_for_row, validate_target_sha
from synthran.core.timeutil import utc_now_iso
from synthran.qualification.policy.common import (
    WorkspacePolicy,
    assert_idle,
    assert_source,
    campaign_lock,
    same_reservation,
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
from synthran.core.errors import SynthranError
from synthran.core.errors import run_command

DEBUG_VALIDATION_SCHEMA = "synthran/physical-debug-validation/v1"


class PhysicalCampaignError(RuntimeError, SynthranError):
    """The protected physical qualification campaign cannot safely continue."""


_now = utc_now_iso
PHYSICAL = base.CampaignKind(
    error=PhysicalCampaignError,
    schema=CAMPAIGN_SCHEMA,
    identity=("radio_unit",),
    export_files=("campaign.json", "radio-validation.json", "debug-validation.json"),
    export_directories=("rows", "rejections"),
    overlap="physical live workspace and source checkout cannot overlap",
    collision="physical campaign identifier collision",
    not_torn_down="the previous physical row is not terminally torn-down",
    reader_claim="reader service ownership remains after physical teardown",
    row_exists="retained physical campaign row already exists",
    deploy_failed="production physical deployment failed with status {status}",
    teardown_failed="selected physical teardown failed with status {status}",
    accepted_invalid=("accepted-testbed physical evidence validation failed: {error}"),
)
_result_directories = base.result_directories


def _campaign_id(target_sha: str, radio_unit: str, mode: str) -> str:
    return base.campaign_id(target_sha, radio_unit, mode)


def _clone_source(source: Path, target_sha: str, destination: Path) -> None:
    base.clone_source(
        source, target_sha, destination, kind=PHYSICAL, verify=assert_source
    )


def _invoke_deploy(source: Path, scenario: Path) -> tuple[int, Path]:
    return base.invoke_deploy(
        source, scenario, kind=PHYSICAL, directories=_result_directories
    )


def _invoke_teardown(source: Path) -> int:
    return base.invoke_teardown(source)


PHYSICAL_WORKSPACE = WorkspacePolicy(
    lock_name="physical.lock",
    campaign_schema=CAMPAIGN_SCHEMA,
    error=PhysicalCampaignError,
    root_symlink="physical live root cannot be a symlink",
    unreconciled="unreconciled physical campaign requires explicit recovery",
    unknown_state="unrecognized physical live workspace state requires reconciliation",
    storage_symlink="physical campaign storage cannot be a symlink",
    retained_state="unrecognized retained physical campaign state",
    unfinished="unfinished physical campaign requires explicit recovery",
    not_torn_down="prior physical deployment is not torn-down",
    reader_claim="prior physical reader ownership requires explicit recovery",
    lock_held="another physical campaign holds the workspace lock",
)


def _assert_idle(root: Path) -> None:
    assert_idle(root, PHYSICAL_WORKSPACE)


@contextmanager
def _campaign_lock(root: Path) -> Iterator[None]:
    with campaign_lock(root, PHYSICAL_WORKSPACE):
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
    base.require_separate_workspace(source, live_root, PHYSICAL)
    assert_source(source, target_sha)

    with _campaign_lock(live_root):
        campaign_id = _campaign_id(target_sha, radio_unit, mode)
        campaign_dir = live_root / "campaigns" / campaign_id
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
        base.open_campaign(live_root, campaign_dir, campaign, PHYSICAL)
        console = Console(
            f"Physical campaign {campaign_id}",
            tuple(str(row["id"]) for row in rows),
        )
        console.begin(
            [
                ("Mode", mode),
                ("Radio unit", radio_unit),
                ("Target source", target_sha),
                ("Minimum remaining coverage", f"{minimum_minutes} min"),
                ("Live root", str(live_root)),
            ]
        )
        progress = base.Progress("unsupported-rejections", console=console)
        console.enter(progress.phase, None)

        try:
            campaign["rejections"] = _prove_rejections(
                campaign_dir=campaign_dir,
                radio_unit=radio_unit,
                target_sha=target_sha,
                workflow_control_sha=workflow_control_sha,
            )

            progress.enter("resource-discovery")
            initial_discovery = discover_resources()
            campaign["resource_discovery"] = initial_discovery

            progress.enter("dual-authority")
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

            progress.enter("source-clone")
            _clone_source(source, target_sha, campaign_source)

            for index, row in enumerate(rows):
                current_row = str(row["id"])
                progress.enter("row-preflight", current_row)
                if index:
                    base.require_previous_torn_down(campaign_source, PHYSICAL)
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
                    not same_reservation(campaign["authority"]["pos"], authority["pos"])
                    or authority["r2lab"] != campaign["authority"]["r2lab"]
                ):
                    raise PhysicalCampaignError(
                        "scarce-resource authority changed during the campaign"
                    )
                scenario = _write_scenario(campaign_source, row, minimum_minutes)
                write_record(
                    live_root / "active.json",
                    base.active_record(campaign, PHYSICAL, current_row),
                )
                base.run_deployed_row(
                    progress=progress,
                    kind=PHYSICAL,
                    live_root=live_root,
                    campaign_dir=campaign_dir,
                    campaign=campaign,
                    export_dir=export_dir,
                    target_sha=target_sha,
                    scenario=scenario,
                    row_record=lambda run_id, deployed, status: _row_record(
                        row=row,
                        run_id=run_id,
                        target_sha=target_sha,
                        minimum_minutes=minimum_minutes,
                        resource_discovery=discovery,
                        authority=authority,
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
            base.export_campaign(
                campaign_dir,
                export_dir,
                files=PHYSICAL.export_files,
                directories=PHYSICAL.export_directories,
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
                kind=PHYSICAL,
                error=error,
            )
            if isinstance(error, PhysicalCampaignError):
                raise
            raise PhysicalCampaignError(str(error)) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="synthran qualify physical",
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


def _main(argv: list[str] | None = None) -> int:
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


def main(argv: list[str] | None = None) -> int:
    """Run the command; an expected failure is reported in one line."""
    return run_command(lambda: _main(argv), program="synthran qualify physical")


if __name__ == "__main__":
    raise SystemExit(main())
