"""Machine-readable stage ledger of one deployment run.

The ledger is derived from the evidence a run already writes and never
changes that evidence. Each stage of
``reserve → prepare → bootstrap → transport → core → ran → ue → acceptance →
workload → cleanup`` gets one status:

- ``succeeded`` or ``failed`` from the stage's own records;
- ``skipped`` when every record was skipped, or when the stage left no record
  although the run passed it;
- ``not-reached`` when the stage left no record and the run failed before it;
- ``pending`` when the stage left no record and the run, or its cleanup, has
  not finished.

Stages are listed in that vocabulary order. Whether a stage was passed or not
reached follows the order in which the controller runs them: the R2Lab RRU and
UE setup run after Kubernetes bootstrap and before the network plays, and
cleanup runs whatever the outcome, so it never marks an earlier stage as passed. Each stage names its timing records and the
evidence files it read, with their SHA-256 digests.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from synthran.core.errors import run_command
from synthran.core.hashing import file_sha256
from synthran.core.jsonio import dumps_document, write_text_atomic
from synthran.core.timeutil import utc_now_iso

SCHEMA = "synthran/deployment-stages/v1"
ARTIFACT = "deployment-stages.json"
STAGES = (
    "reserve",
    "prepare",
    "bootstrap",
    "transport",
    "core",
    "ran",
    "ue",
    "acceptance",
    "workload",
    "cleanup",
)
EXECUTION_ORDER = (
    "reserve",
    "prepare",
    "bootstrap",
    "ue",
    "transport",
    "core",
    "ran",
    "acceptance",
    "workload",
    "cleanup",
)
# Timing records (phase, scope or None for any scope) owned by each stage.
TIMING = {
    "reserve": (("reservation", None),),
    "prepare": (
        ("pos_image_staging", None),
        ("pos_reset", None),
        ("ssh_readiness", None),
        ("boot_parameter_mutation", None),
        ("bootstrap_reboot", None),
    ),
    "bootstrap": (("kubernetes_bootstrap", None),),
    "transport": (("stack_deployment", "transport"),),
    "core": (("stack_deployment", "core"),),
    "ran": (("stack_deployment", "ran"), ("r2lab_rru_setup", None)),
    "ue": (("ue_setup", None),),
    "acceptance": (("verification", None),),
}
# Evidence files read for each stage, relative to the run directory.
EVIDENCE = {
    "reserve": ("reservation-authority.json", "pos-selection.json", "r2lab-lease.json"),
    "prepare": ("bootstrap-evidence.json",),
    "acceptance": (
        "deployment-fingerprint.json",
        "live-deployment-evidence.json",
        "acceptance-cluster.json",
    ),
    "cleanup": ("teardown-result.json", "namespace-absence.json"),
}
# Timing phases that run at another position than the stage they belong to.
_RUN_POSITION = {"r2lab_rru_setup": "ue"}
_FAILED_RECORDS = {"failed", "incomplete"}


def _read(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _evidence(run: Path, names: tuple[str, ...]) -> list[dict[str, str]]:
    return [
        {"path": name, "sha256": "sha256:" + file_sha256(run / name)}
        for name in names
        if (run / name).is_file()
    ]


def _timing(run: Path) -> list[dict[str, Any]]:
    value = _read(run / "phase-timings.json") or {}
    records = value.get("records")
    return (
        [item for item in records if isinstance(item, dict)]
        if isinstance(records, list)
        else []
    )


def _matches(record: dict[str, Any], phase: str, scope: str | None) -> bool:
    return record.get("phase") == phase and (
        scope is None or str(record.get("scope", "")) == scope
    )


def _records(stage: str, timing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    selected = [
        record
        for record in timing
        if any(_matches(record, phase, scope) for phase, scope in TIMING.get(stage, ()))
    ]
    if stage in {"transport", "core", "ran"} and not any(
        record.get("phase") == "stack_deployment" and record.get("scope")
        for record in timing
    ):
        # Runs without per-play records share the whole stack deployment record.
        selected += [
            record
            for record in timing
            if record.get("phase") == "stack_deployment" and not record.get("scope")
        ]
    return selected


def _status_of_records(records: list[dict[str, Any]]) -> str | None:
    statuses = {str(record.get("status")) for record in records}
    if not records:
        return None
    if statuses & _FAILED_RECORDS:
        return "failed"
    if "running" in statuses:
        return "pending"
    if statuses == {"skipped"}:
        return "skipped"
    return "succeeded"


def _outcome(run: Path) -> dict[str, Any]:
    exit_file = run / "controller-exit-code"
    exit_code: int | None = None
    if exit_file.is_file():
        try:
            exit_code = int(exit_file.read_text(encoding="utf-8").strip())
        except ValueError:
            exit_code = None
    fingerprint = _read(run / "deployment-fingerprint.json") or {}
    if exit_code is None:
        status = "running" if not exit_file.exists() else "failed"
    elif exit_code == 0 and fingerprint.get("status") == "accepted-testbed":
        status = "succeeded"
    else:
        status = "failed"
    outcome: dict[str, Any] = {"status": status, "exit_code": exit_code}
    failure = fingerprint.get("failure")
    if isinstance(failure, dict):
        outcome["failure"] = failure
    return outcome


def _acceptance(
    run: Path, records: list[dict[str, Any]], outcome: dict[str, Any]
) -> str | None:
    fingerprint = _read(run / "deployment-fingerprint.json") or {}
    if fingerprint.get("status") == "accepted-testbed":
        return "succeeded"
    failure = fingerprint.get("failure")
    if fingerprint.get("status") == "failed" and isinstance(failure, dict):
        if str(failure.get("phase", "")).startswith(
            ("accepted-testbed", "provisioning-complete")
        ):
            return "failed"
    return _status_of_records(records)


def _workload(operations: list[Path]) -> tuple[str | None, list[dict[str, str]]]:
    statuses = []
    evidence = []
    for directory in operations:
        record = directory / "operation.json"
        value = _read(record) or {}
        statuses.append(value.get("status"))
        if record.is_file():
            evidence.append(
                {"path": str(record), "sha256": "sha256:" + file_sha256(record)}
            )
    if not statuses:
        return None, evidence
    if any(status in {"failed", "recovery-required"} for status in statuses):
        return "failed", evidence
    if all(status == "complete" for status in statuses):
        return "succeeded", evidence
    return "pending", evidence


def _cleanup(run: Path) -> str:
    result = _read(run / "teardown-result.json")
    if result is None:
        return "pending"
    status = result.get("status")
    if status == "torn-down":
        return "succeeded"
    if status == "failed":
        return "failed"
    return "pending"


def build(
    run_dir: str | Path, operations: list[str | Path] | None = None
) -> dict[str, Any]:
    """The stage ledger of ``run_dir``; reader operation directories are optional."""

    run = Path(run_dir)
    timing = _timing(run)
    outcome = _outcome(run)
    status: dict[str, str | None] = {}
    records: dict[str, list[dict[str, Any]]] = {}
    evidence: dict[str, list[dict[str, str]]] = {}
    for stage in STAGES:
        records[stage] = _records(stage, timing)
        evidence[stage] = _evidence(run, EVIDENCE.get(stage, ()))
        status[stage] = _status_of_records(records[stage])
    status["acceptance"] = _acceptance(run, records["acceptance"], outcome)
    status["workload"], evidence["workload"] = _workload(
        [Path(item) for item in operations or ()]
    )
    status["cleanup"] = _cleanup(run)
    if evidence["reserve"] and status["reserve"] is None:
        authority = _read(run / "reservation-authority.json") or {}
        if authority.get("status") == "failed":
            status["reserve"] = "failed"
        elif authority.get("status") == "ready":
            status["reserve"] = "succeeded"

    positions = [
        EXECUTION_ORDER.index(_RUN_POSITION.get(str(record.get("phase")), stage))
        for stage in STAGES
        for record in records[stage]
    ] + [
        EXECUTION_ORDER.index(stage)
        for stage in ("reserve", "acceptance", "workload")
        if status[stage] is not None
    ]
    reached = max(positions, default=-1)
    stages = []
    reasons: dict[str, str] = {}
    for stage in STAGES:
        value = status[stage]
        if value is None:
            if (
                EXECUTION_ORDER.index(stage) < reached
                or outcome["status"] == "succeeded"
            ):
                value = "skipped"
                reasons[stage] = "no record; the run passed this stage without it"
            elif outcome["status"] == "failed":
                value = "not-reached"
                reasons[stage] = "the run failed before this stage"
            else:
                value = "pending"
                reasons[stage] = "the run has not reached this stage yet"
            if stage == "workload" and outcome["status"] == "succeeded":
                reasons[stage] = "no reader operation was recorded for this deployment"
        entry: dict[str, Any] = {
            "stage": stage,
            "status": value,
            "records": records[stage],
            "evidence": evidence[stage],
        }
        if stage in reasons:
            entry["reason"] = reasons[stage]
        stages.append(entry)
    failed = [entry["stage"] for entry in stages if entry["status"] == "failed"]
    first_failed = min(failed, key=EXECUTION_ORDER.index) if failed else None
    return {
        "schema": SCHEMA,
        "run_id": run.name,
        "generated_at": utc_now_iso(),
        "outcome": {**outcome, "failed_stage": first_failed},
        "stages": stages,
    }


def write(
    run_dir: str | Path, operations: list[str | Path] | None = None
) -> dict[str, Any]:
    ledger = build(run_dir, operations)
    write_text_atomic(Path(run_dir) / ARTIFACT, dumps_document(ledger))
    return ledger


def _main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="synthran testbed stages",
        description="Write and print the stage ledger of one deployment run.",
    )
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument(
        "--operation",
        action="append",
        default=[],
        type=Path,
        help="a reader operation output directory of this deployment",
    )
    args = parser.parse_args(argv)
    if not args.run_dir.is_dir():
        raise FileNotFoundError(f"deployment run directory not found: {args.run_dir}")
    print(dumps_document(write(args.run_dir, args.operation)), end="")


def main(argv: list[str] | None = None) -> None:
    """Run the command; an expected failure is reported in one line."""
    return run_command(lambda: _main(argv), program="synthran testbed stages")


if __name__ == "__main__":
    main()
