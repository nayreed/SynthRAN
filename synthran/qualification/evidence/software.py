"""Artifact-only validation of canonical software qualification and cleanup proof."""

from __future__ import annotations

from contextlib import chdir
import datetime as dt
import math
from pathlib import Path
import tempfile

import yaml

from synthran.testbed.acceptance import (
    validate_live_evidence,
    validate_prerequisite_evidence,
)
from synthran.core.timeutil import parse_iso_datetime
from synthran.core.validate import require
from synthran.testbed.identity import validate_current_cluster_runtime
from synthran.testbed.state import (
    build_manifest,
    build_ue_map,
    content_hash,
    resolve_user_plane_targets,
)
from synthran.testbed.inventory import resolve_network_profile, resolve_topology
from synthran.qualification.policy.software import (
    CAMPAIGN_SCHEMA,
    live_scenario,
    read_record,
    reservation_identity,
    software_rows,
)
from synthran.qualification.controller import validate_target_sha
from synthran.testbed.scenario import load_scenario
from synthran.core.paths import SOURCE_ROOT

ROOT = SOURCE_ROOT


def timestamp(value: str) -> dt.datetime:
    result = parse_iso_datetime(value)
    require(result.tzinfo is not None, "evidence timestamp must include timezone")
    return result


def canonical_deployment(row: dict, minimum_minutes: int) -> dict:
    with (
        tempfile.TemporaryDirectory(prefix="synthran-live-policy-") as tmp,
        chdir(ROOT),
    ):
        path = Path(tmp) / "scenario.yml"
        path.write_text(
            yaml.safe_dump(live_scenario(row, minimum_minutes)), encoding="utf-8"
        )
        document = load_scenario(path, deployment_only=True)
        deployment = document["deployment"]
        profile, _ = resolve_network_profile(deployment)
        topology = resolve_topology(deployment)
        ues = resolve_user_plane_targets(
            document, profile, build_ue_map(document, profile), topology
        )
        selected = build_manifest(document, profile, ues, topology)["deployment"]
        for key in ("ansible_vars", "host_vars"):
            selected[f"{key}_hash"] = content_hash(selected.pop(key, {}))
        return selected


def validate_row(
    run: Path, row_id: str, target_sha: str, *, require_teardown: bool = True
) -> dict:
    """Validate retained evidence without SSH, subprocesses, or private execution inputs."""
    validate_target_sha(target_sha)
    row = software_rows("debug", row_id)[0]
    record = read_record(run / "qualification-row.json")
    require(record.get("schema") == "synthran/software-row/v1", "row schema mismatch")
    require(
        record.get("row_id") == row_id
        and record.get("target_source_sha") == target_sha,
        "row/source identity mismatch",
    )
    require(record.get("run_id") == run.name, "row belongs to another production run")
    started = timestamp(record["started_at"])
    deployed = timestamp(record["deploy_completed_at"])
    require(started <= deployed, "invalid deployment observation window")
    require(
        (run / "controller-exit-code").read_text(encoding="utf-8").strip() == "0",
        "deployment controller failed",
    )
    require(
        (run / "source-revision.txt").read_text(encoding="utf-8").strip() == target_sha,
        "deployment source revision differs",
    )
    provenance = read_record(run / "provenance/controller.json")["source"]
    require(
        provenance.get("revision") == target_sha
        and provenance.get("dirty_worktree") is False,
        "controller provenance is not the exact clean source",
    )

    identity = read_record(run / "deployment-fingerprint.json")
    require(identity.get("status") == "accepted-testbed", "row is not accepted-testbed")
    expected = canonical_deployment(row, record["minimum_remaining_minutes"])
    require(
        identity.get("deployment") == expected,
        "accepted configuration differs from canonical live row",
    )
    live = validate_live_evidence(
        run / "deployment-fingerprint.json",
        run / "live-deployment-evidence.json",
        max_age_seconds=None,
    )
    validate_prerequisite_evidence(identity, run)
    validate_current_cluster_runtime(identity, run / "acceptance-cluster.json")
    require(
        started <= timestamp(identity["accepted_at"]) <= deployed,
        "acceptance is outside this row's execution",
    )
    for observed in [
        live["observed_at"],
        read_record(run / "acceptance-cluster.json")["observed_at"],
        *[binding["user_plane"]["observed_at"] for binding in live["bindings"]],
    ]:
        require(
            started <= timestamp(observed) <= deployed,
            "live observation belongs to a different run window",
        )
    manifest = read_record(run / "execution-manifest.json")
    context = identity["implementation"]["execution_context"]
    require(
        manifest.get("sha256") == content_hash(manifest["files"]) == context["sha256"],
        "execution manifest hash mismatch",
    )
    require(
        manifest.get("file_count") == len(manifest["files"]) == context["file_count"]
        and context["file_count"] > 0,
        "execution manifest is incomplete",
    )

    authority = read_record(run / "reservation-authority.json")
    require(
        authority.get("status") == "ready", "reservation/preparation did not complete"
    )
    require(
        authority.get("selected_nodes") == expected["nodes"],
        "reservation placement differs",
    )
    require(
        authority.get("policies")
        == {
            "provider": "disabled",
            "pos_calendar": "require-existing",
            "host_preparation": "bootstrap",
            "r2lab": "disabled",
        },
        "live acquisition policy changed",
    )
    calendar = authority["pos_calendar"]
    require(
        calendar.get("status") == "required-existing",
        "operator reservation was not preserved",
    )
    require(
        reservation_identity(calendar) == reservation_identity(record["reservation"]),
        "deployment changed reservation identity",
    )
    require(
        set(calendar["nodes"]) == set(expected["nodes"].values())
        and bool(calendar["id"])
        and bool(calendar["owner"]),
        "reservation identity is incomplete",
    )
    coverage_end = timestamp(calendar["end"])
    require(
        timestamp(calendar["start"]) <= started
        and coverage_end
        >= started + dt.timedelta(minutes=record["minimum_remaining_minutes"]),
        "reservation did not cover the requested minimum",
    )

    timings = read_record(run / "phase-timings.json")
    require(
        timings.get("schema") == "synthran/phase-timings/v1", "timing schema mismatch"
    )
    phases = timings.get("records")
    require(isinstance(phases, list) and bool(phases), "timings are missing")
    for phase in phases:
        require(
            phase.get("status") in {"success", "skipped"},
            "failed or unfinished timing phase",
        )
        duration = phase.get("elapsed_seconds")
        require(
            type(duration) in (int, float)
            and math.isfinite(duration)
            and duration >= 0,
            "invalid timing duration",
        )
        require(
            started
            <= timestamp(phase["started_at"])
            <= timestamp(phase["completed_at"])
            <= deployed,
            "timing outside deployment window",
        )
        require(
            phase["phase"]
            not in {"pos_image_staging", "pos_reset", "r2lab_rru_setup", "ue_setup"},
            "unexpected fresh or physical phase",
        )
    successful = {
        (phase["phase"], phase.get("scope", ""))
        for phase in phases
        if phase["status"] == "success"
    }
    require(
        {
            ("reservation", "sop"),
            ("kubernetes_bootstrap", ""),
            ("stack_deployment", ""),
            ("verification", ""),
        }
        <= successful,
        "required successful timing phases are missing",
    )

    result = {
        "row_id": row_id,
        "run_id": run.name,
        "target_source_sha": target_sha,
        "configuration_hash": identity["configuration_hash"],
        "deployment_hash": identity["deployment_hash"],
        "namespace": expected["topology"]["namespace"],
    }
    if require_teardown:
        cleanup = read_record(run / "teardown-result.json")
        require(
            cleanup.get("schema") == "synthran/testbed-teardown/v1"
            and cleanup.get("status") == "torn-down",
            "teardown is incomplete",
        )
        for key in ("run_id", "configuration_hash", "deployment_hash"):
            require(
                cleanup.get(key) == result[key],
                "teardown belongs to another deployment",
            )
        states = {key: value.get("status") for key, value in cleanup["phases"].items()}
        require(
            states
            == {
                "resources": "skipped",
                "namespace": "succeeded",
                "pos_calendar": "preserved",
                "r2lab": "preserved",
            },
            "selected teardown did not preserve operator resources",
        )
        absent = read_record(run / "namespace-absence.json")
        require(
            absent.get("schema") == "synthran/namespace-absence/v1"
            and absent.get("absent") is True,
            "namespace absence is unproven",
        )
        for key in ("run_id", "configuration_hash", "namespace"):
            require(
                absent.get(key) == result[key],
                "namespace absence belongs to another row",
            )
        ended = timestamp(record["teardown_completed_at"])
        require(
            deployed
            <= timestamp(cleanup["started_at"])
            <= timestamp(absent["observed_at"])
            <= timestamp(cleanup["completed_at"])
            <= ended
            <= coverage_end,
            "cleanup is outside the row/reservation window",
        )
        result["status"] = "validated-and-torn-down"
    else:
        result["status"] = "validated-accepted"
    return result


def validate_campaign(root: Path) -> dict:
    campaign = read_record(root / "campaign.json")
    require(
        campaign.get("schema") == CAMPAIGN_SCHEMA
        and campaign.get("status") == "completed",
        "campaign is not complete",
    )
    require(
        campaign.get("mode") == "qualification",
        "debug runs cannot promote software qualification",
    )
    expected = [row["id"] for row in software_rows("qualification")]
    records = campaign["rows"]
    require(
        [row["row_id"] for row in records] == expected,
        "campaign must contain all nine rows in canonical order",
    )
    seen = set()
    hashes = set()
    results = []
    previous = None
    for record in records:
        run_id = record["run_id"]
        require(
            isinstance(run_id, str)
            and Path(run_id).name == run_id
            and run_id not in {"", ".", ".."}
            and run_id not in seen,
            "invalid or reused production run",
        )
        run = root / "rows" / run_id
        require(not run.is_symlink(), "row artifacts cannot be symlinks")
        result = validate_row(run, record["row_id"], campaign["target_source_sha"])
        require(
            result["deployment_hash"] not in hashes,
            "deployment evidence reused across rows",
        )
        seen.add(run_id)
        hashes.add(result["deployment_hash"])
        row_record = read_record(run / "qualification-row.json")
        require(
            reservation_identity(row_record["reservation"])
            == reservation_identity(campaign["reservation"]),
            "reservation changed between rows",
        )
        if previous is not None:
            require(
                timestamp(previous["teardown_completed_at"])
                <= timestamp(row_record["started_at"]),
                "rows overlap before cleanup",
            )
        previous = row_record
        results.append(result)
    return {
        "schema": "synthran/software-validation/v1",
        "target_source_sha": campaign["target_source_sha"],
        "status": "software-qualified",
        "rows": results,
    }
