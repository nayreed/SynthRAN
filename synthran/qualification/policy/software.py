"""Canonical software qualification inputs and durable live workspace fencing."""

from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
from pathlib import Path
from typing import Iterator

from synthran.qualification.controller import fixture_for_row
from synthran.qualification.policy import common
from synthran.qualification.policy.common import (
    assert_source as assert_source,
    read_record as read_record,
    reservation_changed_message as reservation_changed_message,
    reservation_identity as reservation_identity,
    reservation_moves as reservation_moves,
    same_reservation as same_reservation,
    write_record as write_record,
)
from synthran.testbed.candidates import load_matrix
from synthran.testbed.reservation import pos as reservation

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
    if previous is not None and not same_reservation(previous, calendar):
        raise ValueError(reservation_changed_message(previous, calendar))
    return calendar


SOFTWARE_WORKSPACE = common.WorkspacePolicy(
    lock_name="campaign.lock",
    campaign_schema=CAMPAIGN_SCHEMA,
    error=ValueError,
    root_symlink="live root cannot be a symlink",
    unreconciled="unreconciled live campaign: retain state and recover explicitly",
    unknown_state="unrecognized live workspace state requires reconciliation",
    storage_symlink="campaign storage cannot be a symlink",
    retained_state="unrecognized retained campaign state",
    unfinished="unfinished campaign requires explicit cleanup/recovery",
    not_torn_down="prior deployment is not torn-down",
    reader_claim="prior reader service requires explicit cleanup/recovery",
    lock_held="another live campaign holds the workspace lock",
)


def assert_idle(root: Path) -> None:
    """Never infer safety from an absent endpoint after an interrupted deployment."""
    common.assert_idle(root, SOFTWARE_WORKSPACE)


@contextmanager
def workspace_lock(root: Path) -> Iterator[None]:
    """Fence both baseline reconciliation and counted campaign mutation."""
    with common.workspace_lock(root, SOFTWARE_WORKSPACE):
        yield


@contextmanager
def campaign_lock(root: Path) -> Iterator[None]:
    with common.campaign_lock(root, SOFTWARE_WORKSPACE):
        yield
