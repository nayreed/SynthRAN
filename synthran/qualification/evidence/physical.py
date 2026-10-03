"""Artifact-only validation of physical matrix qualification and cleanup proof."""

from __future__ import annotations

from contextlib import chdir
import datetime as dt
import math
from pathlib import Path
import re
import tempfile
from typing import Any

import yaml

from synthran.testbed.acceptance import (
    accepted_deployment_hash,
    validate_live_evidence,
    validate_prerequisite_evidence,
)
from synthran.qualification.controller import validate_target_sha
from synthran.testbed.identity import validate_current_cluster_runtime
from synthran.testbed.state import (
    build_manifest,
    build_ue_map,
    content_hash,
    resolve_user_plane_targets,
)
from synthran.testbed.inventory import resolve_network_profile, resolve_topology
from synthran.qualification.policy.software import read_record, reservation_identity
from synthran.qualification.policy.physical import (
    AUTHORITY_SNAPSHOT_SCHEMA,
    CANONICAL_REJECTION,
    RESOURCE_DISCOVERY_SCHEMA,
    physical_rows,
    physical_scenario,
    r2lab_identity,
    unsupported_rows,
)
from synthran.testbed.scenario import load_scenario
from synthran.core.hashing import file_sha256
from synthran.core.timeutil import parse_iso_datetime
from synthran.core.validate import require
from synthran.core.paths import SOURCE_ROOT

ROOT = SOURCE_ROOT
ROW_SCHEMA = "synthran/physical-row/v1"
REJECTION_SCHEMA = "synthran/physical-row-rejection/v1"
CAMPAIGN_SCHEMA = "synthran/physical-campaign/v1"
RADIO_VALIDATION_SCHEMA = "synthran/physical-radio-validation/v1"
FINAL_VALIDATION_SCHEMA = "synthran/physical-validation/v1"


def timestamp(value: object) -> dt.datetime:
    require(isinstance(value, str) and bool(value), "evidence timestamp is missing")
    result = parse_iso_datetime(value)
    require(result.tzinfo is not None, "evidence timestamp must include timezone")
    return result.astimezone(dt.timezone.utc)


def _sha256(path: Path) -> str:
    return "sha256:" + file_sha256(path)


def canonical_deployment(row: dict[str, Any], minimum_minutes: int) -> dict[str, Any]:
    with (
        tempfile.TemporaryDirectory(prefix="synthran-physical-policy-") as tmp,
        chdir(ROOT),
    ):
        path = Path(tmp) / "scenario.yml"
        path.write_text(
            yaml.safe_dump(physical_scenario(row, minimum_minutes)),
            encoding="utf-8",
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


def _validate_bootstrap(
    run: Path, expected: dict[str, Any], authority: dict[str, Any]
) -> None:
    host_preparation = authority.get("host_preparation")
    require(
        isinstance(host_preparation, dict)
        and host_preparation.get("mode") == "bootstrap"
        and host_preparation.get("mutations") == [],
        "physical qualification requires non-destructive bootstrap preparation",
    )
    bootstrap = read_record(run / "bootstrap-evidence.json")
    require(
        bootstrap.get("host_preparation") == "bootstrap",
        "bootstrap evidence does not describe bootstrap mode",
    )
    for host in dict.fromkeys(expected["nodes"].values()):
        preflight = read_record(run / f"sop-preflight-{host}.json")
        require(
            preflight.get("host_preparation") == "bootstrap",
            f"{host} preflight is not bound to bootstrap mode",
        )
        classification = read_record(run / f"sop-bootstrap-classification-{host}.json")
        require(
            classification.get("classification")
            in {"healthy", "repairable-in-place", "reboot-required"},
            f"{host} bootstrap classification is not acceptable",
        )


def _validate_physical_health(
    run: Path, row: dict[str, Any], expected: dict[str, Any]
) -> None:
    ran_node = expected["nodes"]["ran"]
    host = read_record(run / "provenance" / f"host-{ran_node}.json")
    require(
        host.get("schema_version") == 2
        and host.get("host") == ran_node
        and host.get("host_preparation") == "bootstrap"
        and isinstance(host.get("uhd"), str)
        and bool(host["uhd"].strip()),
        "RAN host provenance does not prove a physical UHD runtime",
    )

    radio = row["radio_unit"]
    if row["ran"] == "oai":
        health = read_record(run / "provenance/oai-n3xx-rf-health.json")
        require(
            health.get("schema_version") == 1
            and health.get("radio") == radio
            and health.get("rf_ready") is True
            and re.search(r"RU [0-9]+ rf device ready", str(health.get("signal", "")))
            is not None,
            "OAI N3xx RF-device readiness evidence is incomplete",
        )
        if radio == "n320":
            network = read_record(run / "provenance/oai-n320-network-readiness.json")
            require(
                network.get("schema_version") == 1,
                "OAI N320 dual-SFP readiness schema mismatch",
            )
            sfp0 = network.get("sfp0")
            sfp1 = network.get("sfp1")
            for name, link in (("sfp0", sfp0), ("sfp1", sfp1)):
                require(
                    isinstance(link, dict)
                    and link.get("reachable") is True
                    and bool(link.get("ip"))
                    and bool(link.get("mac"))
                    and link.get("mac") == link.get("neighbor_mac"),
                    f"OAI N320 {name} readiness is incomplete",
                )
            require(
                sfp0["mac"] != sfp1["mac"],
                "OAI N320 dual-SFP evidence collapsed to one physical MAC",
            )
            runtime = read_record(run / "provenance/oai-n320-runtime.json")
            require(
                runtime.get("schema_version") == 2
                and runtime.get("rf_ready") is True
                and runtime.get("n2", {}).get("signal")
                == "Received NGSetupResponse from AMF"
                and "sha256:" in str(runtime.get("imageID", "")),
                "OAI N320 runtime/source attestation is incomplete",
            )
            sources = runtime.get("sources")
            require(
                isinstance(sources, dict)
                and re.fullmatch(
                    r"[0-9a-f]{40}", str(sources.get("helper_revision", ""))
                )
                is not None
                and re.fullmatch(
                    r"[0-9a-f]{40}", str(sources.get("charts_revision", ""))
                )
                is not None,
                "OAI N320 runtime is not bound to immutable source revisions",
            )
    elif row["ran"] == "srsran":
        health = read_record(run / "provenance/srsran-ran-health.json")
        require(
            health.get("schema_version") == 5
            and health.get("radio") == radio
            and health.get("restart_count_before") == health.get("restart_count_after")
            and "NGSetupResponse" in str(health.get("ng_setup_signal", ""))
            and bool(str(health.get("live_n2_sctp_before", "")).strip())
            and bool(str(health.get("live_n2_sctp_after", "")).strip())
            and health.get("persistent_failure_families") == []
            and str(health.get("live_image_digest", "")).startswith("sha256:"),
            "physical srsRAN stability/N2/RF-health evidence is incomplete",
        )
    else:
        raise ValueError("physical qualification selected a non-physical RAN")


def _validate_teardown(
    run: Path,
    row: dict[str, Any],
    expected: dict[str, Any],
    result: dict[str, Any],
    record: dict[str, Any],
    deployed: dt.datetime,
    coverage_end: dt.datetime,
) -> None:
    cleanup = read_record(run / "teardown-result.json")
    require(
        cleanup.get("schema") == "synthran/testbed-teardown/v1"
        and cleanup.get("status") == "torn-down",
        "physical teardown is incomplete",
    )
    for key in ("run_id", "configuration_hash", "deployment_hash"):
        require(
            cleanup.get(key) == result[key], "teardown belongs to another deployment"
        )
    states = {key: value.get("status") for key, value in cleanup["phases"].items()}
    require(
        states
        == {
            "resources": "succeeded",
            "namespace": "succeeded",
            "pos_calendar": "preserved",
            "r2lab": "preserved",
        },
        "physical teardown did not clean selected resources while preserving reservations",
    )

    rru_log = (run / f"r2lab-rru-{row['radio_unit']}-teardown-stop.log").read_text(
        encoding="utf-8"
    )
    require(
        "phase=teardown" in rru_log
        and f"rru={row['radio_unit']}" in rru_log
        and "expected_rc=1" in rru_log
        and "rc=1" in rru_log,
        "selected RRU teardown evidence is incomplete",
    )
    for ue in expected["ues"]:
        device = ue["device"]
        mode = ue["tunnel"]["mode"]
        stop = (run / f"r2lab-ue-{device}-teardown-stop.log").read_text(
            encoding="utf-8"
        )
        require(
            "phase=teardown" in stop
            and f"device={device}" in stop
            and f"mode={mode}" in stop
            and "outcome=stopped" in stop
            and "interface=wwan0" in stop,
            f"selected UE teardown evidence is incomplete for {device}",
        )
        if mode == "mbim":
            require(
                "mbim_session=0" in stop, f"MBIM teardown lost session 0 for {device}"
            )

    absent = read_record(run / "namespace-absence.json")
    require(
        absent.get("schema") == "synthran/namespace-absence/v1"
        and absent.get("absent") is True,
        "namespace absence is unproven",
    )
    for key in ("run_id", "configuration_hash", "namespace"):
        require(
            absent.get(key) == result[key], "namespace absence belongs to another row"
        )
    ended = timestamp(record["teardown_completed_at"])
    require(
        deployed
        <= timestamp(cleanup["started_at"])
        <= timestamp(absent["observed_at"])
        <= timestamp(cleanup["completed_at"])
        <= ended
        <= coverage_end,
        "physical cleanup is outside the row/reservation window",
    )


def _transport_witnesses(
    row: dict[str, Any], run_id: str, target_sha: str, expected: dict[str, Any]
) -> list[dict[str, Any]]:
    return [
        {
            "target_source_sha": target_sha,
            "run_id": run_id,
            "row_id": row["id"],
            "radio_unit": row["radio_unit"],
            "core": row["core"],
            "ran": row["ran"],
            "ue": ue["device"],
            "imsi": ue["imsi"],
            "session": ue["tunnel"].get("mbim_session"),
            "mode": ue["tunnel"]["mode"],
            "interface": ue["tunnel"]["interface"],
        }
        for ue in expected["ues"]
    ]


def validate_row(
    run: Path, row_id: str, target_sha: str, *, require_teardown: bool = True
) -> dict[str, Any]:
    """Validate one retained physical run without network or subprocess access."""
    validate_target_sha(target_sha)
    row = next(
        (
            item
            for radio in ("n300", "n320")
            for item in physical_rows(radio, "qualification")
            if item["id"] == row_id
        ),
        None,
    )
    require(row is not None, "row is not a canonical supported physical row")
    record = read_record(run / "qualification-row.json")
    require(record.get("schema") == ROW_SCHEMA, "physical row schema mismatch")
    require(
        record.get("row_id") == row_id
        and record.get("target_source_sha") == target_sha
        and record.get("radio_unit") == row["radio_unit"],
        "physical row/source/radio identity mismatch",
    )
    require(record.get("run_id") == run.name, "physical row belongs to another run")
    minimum = record.get("minimum_remaining_minutes")
    require(type(minimum) is int and minimum > 0, "invalid minimum remaining coverage")
    started = timestamp(record["started_at"])
    deployed = timestamp(record["deploy_completed_at"])
    require(started <= deployed, "invalid physical deployment observation window")

    discovery = record.get("resource_discovery")
    require(
        isinstance(discovery, dict)
        and discovery.get("schema") == RESOURCE_DISCOVERY_SCHEMA
        and discovery.get("status") == "matched"
        and discovery.get("remote_mutation_performed") is False,
        "read-only live resource discovery proof is missing",
    )
    authority_snapshot = record.get("authority")
    require(
        isinstance(authority_snapshot, dict)
        and authority_snapshot.get("schema") == AUTHORITY_SNAPSHOT_SCHEMA
        and authority_snapshot.get("status") == "ready"
        and authority_snapshot.get("remote_mutation_performed") is False,
        "dual-authority pre-mutation proof is missing",
    )
    require(
        int(authority_snapshot.get("remaining_minutes", {}).get("overlap", -1))
        >= minimum,
        "retained dual-authority overlap is below the requested minimum",
    )

    require(
        (run / "controller-exit-code").read_text(encoding="utf-8").strip() == "0",
        "physical deployment controller failed",
    )
    require(
        (run / "source-revision.txt").read_text(encoding="utf-8").strip() == target_sha,
        "physical deployment source revision differs",
    )
    provenance = read_record(run / "provenance/controller.json")["source"]
    require(
        provenance.get("revision") == target_sha
        and provenance.get("dirty_worktree") is False,
        "physical controller provenance is not the exact clean source",
    )

    expected = canonical_deployment(row, minimum)
    require(
        discovery.get("placement") == expected["nodes"],
        "current POS placement differs from the canonical physical policy",
    )
    identity = read_record(run / "deployment-fingerprint.json")
    require(identity.get("status") == "accepted-testbed", "row is not accepted-testbed")
    require(
        identity.get("deployment") == expected,
        "accepted configuration differs from the canonical physical row",
    )
    require(
        identity.get("configuration_hash") == content_hash(expected),
        "accepted configuration hash is not canonical",
    )
    require(
        identity.get("deployment_hash") == accepted_deployment_hash(identity),
        "accepted deployment hash failed integrity validation",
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
        "acceptance is outside this physical row execution",
    )
    for observed in [
        live["observed_at"],
        read_record(run / "acceptance-cluster.json")["observed_at"],
        *[binding["user_plane"]["observed_at"] for binding in live["bindings"]],
    ]:
        require(
            started <= timestamp(observed) <= deployed,
            "live physical observation belongs to a different row window",
        )

    manifest = read_record(run / "execution-manifest.json")
    context = identity["implementation"]["execution_context"]
    require(
        manifest.get("sha256") == content_hash(manifest["files"]) == context["sha256"],
        "physical execution manifest hash mismatch",
    )
    require(
        manifest.get("file_count") == len(manifest["files"]) == context["file_count"]
        and context["file_count"] > 0,
        "physical execution manifest is incomplete",
    )

    authority = read_record(run / "reservation-authority.json")
    require(
        authority.get("status") == "ready"
        and authority.get("selected_nodes") == expected["nodes"],
        "physical reservation/preparation identity is incomplete",
    )
    require(
        authority.get("policies")
        == {
            "provider": "disabled",
            "pos_calendar": "require-existing",
            "host_preparation": "bootstrap",
            "r2lab": "require-existing",
        },
        "physical acquisition policy changed",
    )
    calendar = authority.get("pos_calendar")
    require(
        isinstance(calendar, dict) and calendar.get("status") == "required-existing",
        "operator POS reservation was not reused",
    )
    require(
        reservation_identity(calendar) == authority_snapshot["pos"],
        "deployment changed the POS reservation identity",
    )
    r2_record = authority.get("r2lab")
    require(
        isinstance(r2_record, dict)
        and r2_record.get("status") == "reused"
        and r2_record.get("policy_mode") == "require-existing",
        "operator R2Lab lease was not reused",
    )
    require(
        r2lab_identity(r2_record) == authority_snapshot["r2lab"],
        "deployment changed the R2Lab lease identity",
    )
    retained_lease = read_record(run / "r2lab-lease.json")
    require(
        r2lab_identity(retained_lease) == authority_snapshot["r2lab"],
        "retained R2Lab lease differs from the pre-mutation authority",
    )

    coverage_end = min(
        timestamp(calendar["end"]),
        dt.datetime.fromtimestamp(
            float(authority_snapshot["r2lab"]["end_epoch"]), tz=dt.timezone.utc
        ),
    )
    require(
        timestamp(calendar["start"]) <= started
        and coverage_end >= started + dt.timedelta(minutes=minimum),
        "dual reservation authority did not cover the requested minimum",
    )
    _validate_bootstrap(run, expected, authority)

    timings = read_record(run / "phase-timings.json")
    require(
        timings.get("schema") == "synthran/phase-timings/v1",
        "physical timing schema mismatch",
    )
    phases = timings.get("records")
    require(isinstance(phases, list) and bool(phases), "physical timings are missing")
    by_phase: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for phase in phases:
        require(
            phase.get("status") in {"success", "skipped"},
            "failed or unfinished physical timing phase",
        )
        duration = phase.get("elapsed_seconds")
        require(
            type(duration) in (int, float)
            and math.isfinite(duration)
            and duration >= 0,
            "invalid physical timing duration",
        )
        require(
            started
            <= timestamp(phase["started_at"])
            <= timestamp(phase["completed_at"])
            <= deployed,
            "physical timing is outside deployment window",
        )
        require(
            phase["phase"] not in {"pos_image_staging", "pos_reset"},
            "fresh/destructive host preparation occurred in a counted row",
        )
        by_phase.setdefault((phase["phase"], phase.get("scope", "")), []).append(phase)
    required = {
        ("reservation", "sop"),
        ("kubernetes_bootstrap", ""),
        ("r2lab_rru_setup", ""),
        ("ue_setup", ""),
        ("stack_deployment", ""),
        ("verification", ""),
    }
    require(required <= set(by_phase), "required physical timing phases are missing")
    for key in required:
        require(
            by_phase[key][-1]["status"] == "success",
            f"required physical phase {key} did not succeed",
        )
    bootstrap_done = timestamp(
        by_phase[("kubernetes_bootstrap", "")][-1]["completed_at"]
    )
    first_physical = min(
        timestamp(by_phase[("r2lab_rru_setup", "")][0]["started_at"]),
        timestamp(by_phase[("ue_setup", "")][0]["started_at"]),
    )
    require(
        bootstrap_done <= first_physical,
        "physical RRU/UE mutation started before SOP bootstrap completed",
    )

    _validate_physical_health(run, row, expected)
    result = {
        "row_id": row_id,
        "run_id": run.name,
        "target_source_sha": target_sha,
        "radio_unit": row["radio_unit"],
        "core": row["core"],
        "ran": row["ran"],
        "configuration_hash": identity["configuration_hash"],
        "deployment_hash": identity["deployment_hash"],
        "evidence_sha256": _sha256(run / "live-deployment-evidence.json"),
        "namespace": expected["topology"]["namespace"],
        "pos": authority_snapshot["pos"],
        "r2lab": authority_snapshot["r2lab"],
        "transport": _transport_witnesses(row, run.name, target_sha, expected),
    }
    if require_teardown:
        _validate_teardown(run, row, expected, result, record, deployed, coverage_end)
        result["status"] = "validated-and-torn-down"
    else:
        result["status"] = "validated-accepted"
    return result


def validate_rejection(
    path: Path, row: dict[str, Any], target_sha: str, radio_unit: str
) -> dict[str, Any]:
    record = read_record(path)
    require(
        record.get("schema") == REJECTION_SCHEMA, "physical rejection schema mismatch"
    )
    require(
        record.get("status") == "expected-reject"
        and record.get("row_id") == row["id"]
        and record.get("radio_unit") == radio_unit
        and record.get("target_source_sha") == target_sha,
        "physical rejection identity mismatch",
    )
    require(
        record.get("reason") == CANONICAL_REJECTION,
        "physical UERANSIM row rejected for a non-canonical reason",
    )
    require(
        record.get("remote_mutation_performed") is False,
        "unsupported physical rejection crossed the remote mutation boundary",
    )
    return record


def validate_radio_campaign(root: Path) -> dict[str, Any]:
    campaign = read_record(root / "campaign.json")
    require(
        campaign.get("schema") == CAMPAIGN_SCHEMA
        and campaign.get("status") == "completed",
        "physical campaign is not complete",
    )
    require(
        campaign.get("mode") == "qualification",
        "debug physical runs cannot promote qualification",
    )
    target_sha = validate_target_sha(campaign.get("target_source_sha", ""))
    radio = campaign.get("radio_unit")
    expected_rows = [row["id"] for row in physical_rows(radio, "qualification")]
    row_records = campaign.get("rows")
    require(
        isinstance(row_records, list)
        and [item.get("row_id") for item in row_records] == expected_rows,
        "radio campaign must contain six supported rows in canonical order",
    )
    rejected_rows = unsupported_rows(radio)
    rejection_ids = campaign.get("rejections")
    require(
        rejection_ids == [row["id"] for row in rejected_rows],
        "radio campaign must retain all three canonical UERANSIM rejections",
    )
    for row in rejected_rows:
        validate_rejection(
            root / "rejections" / f"{row['id']}.json", row, target_sha, radio
        )

    run_ids: set[str] = set()
    config_hashes: set[str] = set()
    deployment_hashes: set[str] = set()
    evidence_hashes: set[str] = set()
    transport_keys: set[tuple[str, str]] = set()
    transport: list[dict[str, Any]] = []
    results: list[dict[str, Any]] = []
    previous_record: dict[str, Any] | None = None
    for item in row_records:
        run_id = item.get("run_id")
        require(
            isinstance(run_id, str)
            and Path(run_id).name == run_id
            and run_id not in {"", ".", ".."}
            and run_id not in run_ids,
            "invalid or reused physical production run",
        )
        run = root / "rows" / run_id
        require(not run.is_symlink(), "physical row artifacts cannot be symlinks")
        result = validate_row(run, item["row_id"], target_sha)
        require(
            result["configuration_hash"] not in config_hashes
            and result["deployment_hash"] not in deployment_hashes
            and result["evidence_sha256"] not in evidence_hashes,
            "physical evidence/configuration hash was reused across rows",
        )
        row_record = read_record(run / "qualification-row.json")
        require(
            row_record["authority"]["pos"] == campaign["authority"]["pos"]
            and row_record["authority"]["r2lab"] == campaign["authority"]["r2lab"],
            "scarce-resource authority changed between physical rows",
        )
        if previous_record is not None:
            require(
                timestamp(previous_record["teardown_completed_at"])
                <= timestamp(row_record["started_at"]),
                "physical rows overlap before selected-resource teardown",
            )
        for witness in result["transport"]:
            key = (witness["row_id"], witness["ue"])
            require(key not in transport_keys, "duplicate physical transport witness")
            transport_keys.add(key)
            transport.append(witness)
        run_ids.add(run_id)
        config_hashes.add(result["configuration_hash"])
        deployment_hashes.add(result["deployment_hash"])
        evidence_hashes.add(result["evidence_sha256"])
        previous_record = row_record
        results.append(result)
    require(
        {item["row_id"] for item in transport} == set(expected_rows),
        "every physical row must contribute an accepted transport witness",
    )
    return {
        "schema": RADIO_VALIDATION_SCHEMA,
        "target_source_sha": target_sha,
        "radio_unit": radio,
        "status": "radio-qualified",
        "rows": results,
        "rejections": [row["id"] for row in rejected_rows],
        "transport_coverage": transport,
    }


def validate_gate(campaign_roots: list[Path]) -> dict[str, Any]:
    require(
        len(campaign_roots) == 2,
        "final physical qualification requires two radio campaigns",
    )

    # Check the cross-campaign promotion invariants from the immutable campaign
    # headers before validating any radio-specific child artifact. This makes a
    # mixed-source final promotion fail for the fundamental same-SHA violation,
    # rather than for a downstream row/rejection identity mismatch caused by
    # comparing one campaign's children against the other source authority.
    headers = [read_record(root / "campaign.json") for root in campaign_roots]
    for campaign in headers:
        require(
            campaign.get("schema") == CAMPAIGN_SCHEMA
            and campaign.get("status") == "completed"
            and campaign.get("mode") == "qualification",
            "final physical qualification requires completed qualification campaigns",
        )
    header_radios = [campaign.get("radio_unit") for campaign in headers]
    require(
        set(header_radios) == {"n300", "n320"} and len(set(header_radios)) == 2,
        "final physical qualification requires one N300 and one N320 campaign",
    )
    header_shas = {
        validate_target_sha(campaign.get("target_source_sha", ""))
        for campaign in headers
    }
    require(
        len(header_shas) == 1,
        "final physical campaigns must use the same target SHA",
    )

    reports = [validate_radio_campaign(root) for root in campaign_roots]
    by_radio = {report["radio_unit"]: report for report in reports}
    require(
        set(by_radio) == {"n300", "n320"} and len(by_radio) == len(reports),
        "final physical qualification requires one N300 and one N320 campaign",
    )
    shas = {report["target_source_sha"] for report in reports}
    require(
        shas == header_shas,
        "validated physical campaign source differs from its promotion header",
    )
    rows = [row for report in reports for row in report["rows"]]
    require(
        len(rows) == 12, "final physical qualification requires twelve supported rows"
    )
    require(
        len({row["row_id"] for row in rows}) == 12,
        "final physical qualification contains duplicate supported rows",
    )
    rejections = [row for report in reports for row in report["rejections"]]
    require(
        len(rejections) == 6 and len(set(rejections)) == 6,
        "final physical qualification requires six unique UERANSIM rejections",
    )
    transport = [item for report in reports for item in report["transport_coverage"]]
    require(
        len({(item["row_id"], item["ue"]) for item in transport}) == len(transport),
        "final transport coverage contains duplicate witnesses",
    )
    modes = {item["mode"] for item in transport}
    require(
        {"mbim", "qmi"} <= modes,
        "final physical qualification requires accepted MBIM and QMI witnesses",
    )
    return {
        "schema": FINAL_VALIDATION_SCHEMA,
        "target_source_sha": next(iter(shas)),
        "status": "physical-qualified",
        "radios": reports,
        "transport_coverage": transport,
    }
