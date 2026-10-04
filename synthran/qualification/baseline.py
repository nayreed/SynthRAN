"""Protected SOP baseline preparation and failed-campaign reconciliation."""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import datetime as dt
import json
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Any, Callable, Sequence

import yaml

from synthran.qualification.evidence.physical import (
    CAMPAIGN_SCHEMA as PHYSICAL_CAMPAIGN_SCHEMA,
)
from synthran.qualification.campaign.physical import PHYSICAL_WORKSPACE
from synthran.qualification.policy import common
from synthran.qualification.policy.physical import physical_rows, physical_scenario
from synthran.qualification.policy.software import (
    CAMPAIGN_SCHEMA,
    SOFTWARE_WORKSPACE,
    assert_source,
    check_coverage,
    live_scenario,
    read_record,
    software_rows,
    write_record,
)
from synthran.testbed.reservation.images import resolve_scenario_pos_image
from synthran.core.process import run_text
from synthran.core.ssh import node_probe_options
from synthran.core.errors import SynthranError
from synthran.core.errors import run_command

BASELINE_SCHEMA = "synthran/software-baseline/v1"
RECOVERY_SCHEMA = "synthran/operator-recovery/v1"
# Phases after which a stopped campaign may be re-imaged: the failed deployment,
# the re-image between rows, a row preflight that refused before deploying, or
# a row step that ended before recording its result. The endpoint check below
# still refuses whenever an accepted deployment remains owned.
RECOVERABLE_PHASES = frozenset(
    {"deployment", "recovery", "row-preflight", "interrupted"}
)


class SoftwareBaselineError(RuntimeError, SynthranError):
    """The protected SOP baseline could not be established safely."""


@dataclass(frozen=True)
class Layer:
    """The live workspace and campaign journal one baseline serves."""

    name: str
    campaign_schema: str
    workspace: common.WorkspacePolicy
    archive: str
    document: Callable[[int], dict[str, Any]]


def _software_document(minimum_minutes: int) -> dict[str, Any]:
    return live_scenario(software_rows("qualification")[0], minimum_minutes)


def _physical_document(minimum_minutes: int) -> dict[str, Any]:
    # Every physical row uses the same SOP placement; the radio does not
    # change which nodes the baseline prepares.
    return physical_scenario(physical_rows("n320", "qualification")[0], minimum_minutes)


LAYERS = {
    "software": Layer(
        name="software",
        campaign_schema=CAMPAIGN_SCHEMA,
        workspace=SOFTWARE_WORKSPACE,
        archive="recovered-live-rfsim",
        document=_software_document,
    ),
    "physical": Layer(
        name="physical",
        campaign_schema=PHYSICAL_CAMPAIGN_SCHEMA,
        workspace=PHYSICAL_WORKSPACE,
        archive="recovered-live-r2lab",
        document=_physical_document,
    ),
}


def _selected_nodes(document: dict[str, Any]) -> list[str]:
    deployment = document.get("deployment")
    if not isinstance(deployment, dict):
        raise SoftwareBaselineError("software baseline requires deployment mapping")
    nodes = deployment.get("nodes")
    if not isinstance(nodes, dict):
        raise SoftwareBaselineError(
            "software baseline requires deployment.nodes mapping"
        )
    selected = list(dict.fromkeys(str(node) for node in nodes.values()))
    if not selected:
        raise SoftwareBaselineError("software baseline selected no SOP nodes")
    return selected


def _record_command(path: Path, result: subprocess.CompletedProcess[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(result.stdout or "", encoding="utf-8")
    stderr = path.with_suffix(path.suffix + ".stderr")
    stderr.write_text(result.stderr or "", encoding="utf-8")


def _allocation_ready(node: str, owner: str, evidence_dir: Path, prefix: str) -> bool:
    result = run_text(["pos", "allocations", "show", node])
    record = evidence_dir / f"{prefix}-{node}-allocation.json"
    _record_command(record, result)
    if result.returncode:
        return False
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        return False
    return (
        isinstance(payload, dict)
        and str(payload.get("owner", "")) == owner
        and isinstance(payload.get("nodes"), list)
        and node in [str(value) for value in payload["nodes"]]
    )


def _ssh_jammy_ready(node: str) -> bool:
    result = run_text(
        [
            "ssh",
            *node_probe_options(),
            f"root@{node}",
            'set -eu; . /etc/os-release; test "${VERSION_CODENAME:-}" = jammy',
        ],
        stdin=subprocess.DEVNULL,
    )
    return result.returncode == 0


def _recovery_campaign(live_root: Path, layer: Layer) -> str | None:
    active_path = live_root / "active.json"
    if active_path.is_symlink():
        raise SoftwareBaselineError(f"{layer.name} active journal cannot be a symlink")
    if not active_path.exists():
        common.assert_idle(live_root, layer.workspace)
        return None

    active = read_record(active_path)
    campaign_id = active.get("campaign_id")
    if active.get("status") != "failed":
        raise SoftwareBaselineError(
            f"existing {layer.name} active state is not failed; "
            "refusing automatic recovery"
        )
    failure = active.get("failure")
    if not isinstance(failure, dict) or failure.get("phase") not in RECOVERABLE_PHASES:
        raise SoftwareBaselineError(
            f"existing {layer.name} failure did not stop before or between deployments"
        )
    if (
        not isinstance(campaign_id, str)
        or not campaign_id
        or campaign_id in {".", ".."}
        or Path(campaign_id).name != campaign_id
    ):
        raise SoftwareBaselineError(
            f"failed {layer.name} journal has invalid campaign_id"
        )

    campaign_dir = live_root / "campaigns" / campaign_id
    campaign_path = campaign_dir / "campaign.json"
    for path in (
        live_root / "campaigns",
        campaign_dir,
        campaign_path,
        campaign_dir / "source",
        campaign_dir / "source/.synthran",
    ):
        if path.is_symlink():
            raise SoftwareBaselineError("failed campaign authority cannot be a symlink")
    if not campaign_path.is_file():
        raise SoftwareBaselineError(
            f"failed {layer.name} campaign journal is incomplete"
        )
    campaign = read_record(campaign_path)
    if (
        active.get("schema") != layer.campaign_schema
        or campaign.get("schema") != layer.campaign_schema
        or campaign.get("campaign_id") != campaign_id
        or campaign.get("target_source_sha") != active.get("target_source_sha")
        or campaign.get("failure") != failure
    ):
        raise SoftwareBaselineError("failed campaign journals disagree on authority")
    if campaign.get("status") != "failed":
        raise SoftwareBaselineError("campaign journal is not terminally failed")
    if not isinstance(campaign.get("rows"), list):
        raise SoftwareBaselineError(
            f"failed {layer.name} campaign journal is incomplete"
        )
    endpoint = campaign_dir / "source/.synthran/active-deployment.json"
    if endpoint.is_symlink():
        raise SoftwareBaselineError("failed campaign authority cannot be a symlink")
    if endpoint.exists() and read_record(endpoint).get("status") != "torn-down":
        raise SoftwareBaselineError(
            "accepted deployment authority exists; normal teardown/recovery is required"
        )
    return campaign_id


def _fresh_scenario(document: dict[str, Any], minimum_minutes: int) -> dict[str, Any]:
    prepared = json.loads(json.dumps(document))
    deployment = prepared["deployment"]
    deployment["reservation"] = {
        "mode": "require-existing",
        "host_preparation": "fresh",
        "duration_minutes": minimum_minutes,
        "image": "ubuntu-jammy",
    }
    deployment["provider"] = {"mode": "disabled"}
    deployment["r2lab_reservation"] = {"mode": "disabled"}
    return prepared


def _run_fresh(
    source: Path,
    scenario_document: dict[str, Any],
    evidence_dir: Path,
) -> None:
    scenario = evidence_dir / "fresh-baseline.yml"
    scenario.parent.mkdir(parents=True, exist_ok=True)
    scenario.write_text(
        yaml.safe_dump(scenario_document, sort_keys=False),
        encoding="utf-8",
    )
    configured, effective = resolve_scenario_pos_image(scenario)
    if configured != effective:
        print(f"Resolved POS image alias {configured} -> {effective}", flush=True)

    recovery_dir = evidence_dir / "fresh-recovery"
    if recovery_dir.exists() or recovery_dir.is_symlink():
        if recovery_dir.is_dir() and not recovery_dir.is_symlink():
            shutil.rmtree(recovery_dir)
        else:
            recovery_dir.unlink()

    completed = subprocess.run(
        [
            sys.executable,
            str(source / "deployment/scripts/reserve_sop.py"),
            str(scenario),
            str(recovery_dir),
        ],
        cwd=source,
        check=False,
    )
    if completed.returncode:
        raise SoftwareBaselineError(
            f"fresh SOP baseline preparation failed with status {completed.returncode}"
        )


def restore_fresh_nodes(
    source: Path,
    document: dict[str, Any],
    minimum_remaining_minutes: int,
    evidence_dir: Path,
    owner: str,
) -> list[str]:
    """Re-image the selected SOP nodes and prove they are caller-owned Jammy hosts."""
    selected = _selected_nodes(document)
    _run_fresh(
        source,
        _fresh_scenario(document, minimum_remaining_minutes),
        evidence_dir,
    )
    for node in selected:
        if not _allocation_ready(node, owner, evidence_dir, "post"):
            raise SoftwareBaselineError(
                f"fresh preparation did not establish caller-owned allocation for {node}"
            )
        if not _ssh_jammy_ready(node):
            raise SoftwareBaselineError(
                f"fresh preparation did not establish Jammy root SSH for {node}"
            )
    return selected


def _archive_failed_campaign(
    live_root: Path,
    campaign_id: str,
    evidence_dir: Path,
    *,
    layer: Layer,
    target_sha: str,
    workflow_control_sha: str,
) -> Path:
    campaign_dir = live_root / "campaigns" / campaign_id
    completed_rows = len(read_record(campaign_dir / "campaign.json")["rows"])
    endpoint = campaign_dir / "source/.synthran/active-deployment.json"
    recovery = {
        "schema": RECOVERY_SCHEMA,
        "status": "reconciled",
        "recovered_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "campaign_id": campaign_id,
        "replacement_target_source_sha": target_sha,
        "recovery_workflow_control_sha": workflow_control_sha,
        "completed_rows": completed_rows,
        "accepted_testbed_reached": completed_rows > 0,
        # A published endpoint here is always a torn-down one.
        "deployment_endpoint_published": endpoint.is_file(),
        "reconciliation": "fresh-pos-reimage-reset-after-pre-acceptance-failure",
        "remote_baseline": {
            "sopnode-f2": "fresh-allocation-image-reset-ssh-ready",
            "sopnode-f3": "fresh-allocation-image-reset-ssh-ready",
        },
    }
    write_record(live_root / "operator-recovery.json", recovery)
    write_record(evidence_dir / "reconciled-failed-campaign.json", recovery)

    fresh = evidence_dir / "fresh-recovery"
    if fresh.is_dir():
        shutil.copytree(fresh, live_root / "fresh-baseline-recovery-evidence")

    archive_root = live_root.parent / layer.archive
    archive_root.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    archive = archive_root / f"{stamp}-{campaign_id}"
    if archive.exists() or archive.is_symlink():
        raise SoftwareBaselineError(
            "failed-campaign archive destination already exists"
        )
    # Keep the locked inode at its original path so another campaign cannot
    # recreate the workspace and acquire a different lock during archival.
    archive.mkdir()
    for path in live_root.iterdir():
        if path.name not in {layer.workspace.lock_name, "active.json"}:
            path.replace(archive / path.name)
    (live_root / "active.json").replace(archive / "active.json")
    (evidence_dir / "recovered-campaign-archive.txt").write_text(
        str(archive) + "\n", encoding="utf-8"
    )
    return archive


def _execute_locked(
    *,
    source: Path,
    live_root: Path,
    target_sha: str,
    workflow_control_sha: str,
    minimum_remaining_minutes: int,
    evidence_dir: Path,
    layer: Layer,
) -> dict[str, Any]:
    source = source.resolve()
    live_root = live_root.expanduser()
    evidence_dir = evidence_dir.resolve()
    evidence_dir.mkdir(parents=True, exist_ok=True)

    assert_source(source, target_sha)
    document = layer.document(minimum_remaining_minutes)
    calendar = check_coverage(document)
    write_record(evidence_dir / "reservation-coverage.json", calendar)

    selected = _selected_nodes(document)
    owner = str(calendar.get("owner", "")).strip()
    if not owner:
        raise SoftwareBaselineError("POS calendar authority has no owner")

    recovery_campaign_id = _recovery_campaign(live_root, layer)
    healthy = recovery_campaign_id is None
    if healthy:
        for node in selected:
            if not _allocation_ready(node, owner, evidence_dir, "pre"):
                healthy = False
                break
            if not _ssh_jammy_ready(node):
                healthy = False
                break

    if healthy:
        status = "reused-existing"
        print(
            "Existing caller-owned SOP allocations are SSH-ready on Ubuntu Jammy; "
            "fresh recovery is unnecessary.",
            flush=True,
        )
    else:
        status = "fresh-prepared"
        restore_fresh_nodes(
            source, document, minimum_remaining_minutes, evidence_dir, owner
        )

    final_calendar = check_coverage(document, previous=calendar)
    write_record(evidence_dir / "reservation-coverage-after.json", final_calendar)

    archive = None
    if recovery_campaign_id is not None:
        archive = _archive_failed_campaign(
            live_root,
            recovery_campaign_id,
            evidence_dir,
            layer=layer,
            target_sha=target_sha,
            workflow_control_sha=workflow_control_sha,
        )
        print(
            f"Archived reconciled failed {layer.name} campaign at {archive}",
            flush=True,
        )

    result: dict[str, Any] = {
        "schema": BASELINE_SCHEMA,
        "layer": layer.name,
        "status": status,
        "target_source_sha": target_sha,
        "workflow_control_sha": workflow_control_sha,
        "nodes": selected,
        "counted_campaign_mutation": False,
    }
    if recovery_campaign_id is not None:
        result["recovered_campaign_id"] = recovery_campaign_id
        result["recovered_campaign_archive"] = str(archive)
    write_record(evidence_dir / "baseline-result.json", result)
    return result


def execute(
    *,
    source: Path,
    live_root: Path,
    target_sha: str,
    workflow_control_sha: str,
    minimum_remaining_minutes: int,
    evidence_dir: Path,
    layer: str = "software",
) -> dict[str, Any]:
    selected_layer = LAYERS[layer]
    live_root = live_root.expanduser()
    with common.workspace_lock(live_root, selected_layer.workspace):
        return _execute_locked(
            source=source,
            live_root=live_root,
            target_sha=target_sha,
            workflow_control_sha=workflow_control_sha,
            minimum_remaining_minutes=minimum_remaining_minutes,
            evidence_dir=evidence_dir,
            layer=selected_layer,
        )


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="synthran qualify baseline",
        description=(
            "Prepare or reconcile the protected SOP baseline before a counted "
            "software or physical qualification campaign."
        ),
    )
    parser.add_argument("--layer", choices=sorted(LAYERS), default="software")
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--live-root", type=Path, required=True)
    parser.add_argument("--target-sha", required=True)
    parser.add_argument("--workflow-control-sha", required=True)
    parser.add_argument("--minimum-remaining-minutes", type=int, required=True)
    parser.add_argument("--evidence-dir", type=Path, required=True)
    return parser


def _main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    try:
        execute(
            source=args.source,
            live_root=args.live_root,
            target_sha=args.target_sha,
            workflow_control_sha=args.workflow_control_sha,
            minimum_remaining_minutes=args.minimum_remaining_minutes,
            evidence_dir=args.evidence_dir,
            layer=args.layer,
        )
    except (SoftwareBaselineError, OSError, ValueError, yaml.YAMLError) as exc:
        raise SystemExit(str(exc)) from exc
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command; an expected failure is reported in one line."""
    return run_command(lambda: _main(argv), program="synthran qualify baseline")


if __name__ == "__main__":
    raise SystemExit(main())
