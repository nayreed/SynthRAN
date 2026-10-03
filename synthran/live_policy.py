"""Canonical software qualification inputs and durable live workspace fencing."""

from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import subprocess
from typing import Iterator

from .controller_qualification import fixture_for_row, validate_target_sha
from .qualification import load_matrix
from . import reservation

CAMPAIGN_SCHEMA = "synthran/software-campaign/v1"


def software_rows(mode: str, row_id: str = "") -> list[dict]:
    rows = [row for row in load_matrix()["rows"] if row["platform"] == "rfsim"]
    if len(rows) != 9 or any(row["state"] == "unsupported" for row in rows):
        raise ValueError("software qualification requires nine canonical candidates")
    if mode == "qualification" and not row_id:
        return rows
    if mode == "debug" and row_id:
        selected = [row for row in rows if row["id"] == row_id]
        if selected:
            return selected
    raise ValueError("use qualification without a row, or debug with one RFSIM row")


def coverage_minutes(value: int) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("minimum remaining coverage must be positive integer minutes")
    return value


def live_scenario(row: dict, minimum_minutes: int) -> dict:
    canonical = software_rows("debug", str(row.get("id", "")))[0]
    if row != canonical:
        raise ValueError("live row differs from the canonical matrix")
    document = fixture_for_row(canonical)
    document["deployment"]["reservation"] = {
        "mode": "require-existing",
        "host_preparation": "bootstrap",
        "duration_minutes": coverage_minutes(minimum_minutes),
    }
    return document


def assert_source(root: Path, target_sha: str) -> None:
    validate_target_sha(target_sha)
    for args, expected in (
        (["rev-parse", "HEAD"], target_sha),
        (["status", "--porcelain"], ""),
    ):
        result = subprocess.run(
            ["git", "-C", str(root), *args], text=True, capture_output=True, check=True
        )
        if result.stdout.strip() != expected:
            raise ValueError(
                "live qualification requires the exact clean target source"
            )


def reservation_identity(calendar: dict) -> dict:
    return {key: calendar[key] for key in ("id", "owner", "nodes", "start", "end")}


def check_coverage(document: dict, previous: dict | None = None) -> dict:
    """Inspect existing POS authority without preparing hosts or acquiring resources."""
    deployment = document["deployment"]
    policy = deployment["reservation"]
    if policy["mode"] != "require-existing":
        raise ValueError("live campaign cannot create or bypass a POS reservation")
    coverage_minutes(policy["duration_minutes"])
    selected = list(dict.fromkeys(deployment["nodes"].values()))
    calendar = reservation.acquire_calendar(
        policy,
        selected=selected,
        owner=reservation._owner(),
        now=dt.datetime.now(dt.timezone.utc),
    )
    if calendar.get("status") != "required-existing":
        raise ValueError("POS authority was not an existing operator reservation")
    if previous is not None and reservation_identity(calendar) != reservation_identity(
        previous
    ):
        raise ValueError("operator reservation identity changed during the campaign")
    return calendar


def write_record(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as stream:
        json.dump(value, stream, indent=2, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)


def read_record(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"live evidence must be a JSON object: {path.name}")
    return value


def assert_idle(root: Path) -> None:
    """Never infer safety from an absent endpoint after an interrupted deployment."""
    if root.is_symlink():
        raise ValueError("live root cannot be a symlink")
    if (root / "active.json").exists() or (root / "active.json").is_symlink():
        raise ValueError(
            "unreconciled live campaign: retain state and recover explicitly"
        )
    if not root.exists():
        return
    unknown = set(path.name for path in root.iterdir()) - {"campaign.lock", "campaigns"}
    if unknown:
        raise ValueError("unrecognized live workspace state requires reconciliation")
    campaigns = root / "campaigns"
    if campaigns.is_symlink():
        raise ValueError("campaign storage cannot be a symlink")
    if not campaigns.exists():
        return
    for directory in campaigns.iterdir():
        if directory.is_symlink() or not directory.is_dir():
            raise ValueError("unrecognized retained campaign state")
        record = read_record(directory / "campaign.json")
        if (
            record.get("schema") != CAMPAIGN_SCHEMA
            or record.get("status") != "completed"
        ):
            raise ValueError("unfinished campaign requires explicit cleanup/recovery")
        endpoint = read_record(directory / "source/.synthran/active-deployment.json")
        if endpoint.get("status") != "torn-down":
            raise ValueError("prior deployment is not torn-down")
        if (directory / "source/.synthran/reader-service-claim.json").exists():
            raise ValueError("prior reader service requires explicit cleanup/recovery")


@contextmanager
def workspace_lock(root: Path) -> Iterator[None]:
    """Fence both baseline reconciliation and counted campaign mutation."""
    if root.is_symlink():
        raise ValueError("live root cannot be a symlink")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = root / "campaign.lock"
    descriptor = os.open(lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise ValueError(
                "another live campaign holds the workspace lock"
            ) from error
        yield


@contextmanager
def campaign_lock(root: Path) -> Iterator[None]:
    with workspace_lock(root):
        assert_idle(root)
        yield
