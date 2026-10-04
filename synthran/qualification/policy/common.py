"""Workspace fencing and retained records shared by the live qualification campaigns.

The software and physical campaigns fence their live workspaces with the same
mechanism: an exclusive lock file inside the workspace, then a check that no
campaign is unreconciled before a new one starts. Each campaign keeps its own
lock file, campaign schema, error type and messages in a ``WorkspacePolicy``,
so neither the lock identity nor any message changes.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import subprocess
from typing import Iterator

from synthran.core.jsonio import write_json_atomic
from synthran.core.locks import acquire_exclusive, open_private_lock
from synthran.qualification.controller import validate_target_sha


@dataclass(frozen=True)
class WorkspacePolicy:
    """Lock file, campaign schema, error type and messages of one live workspace."""

    lock_name: str
    campaign_schema: str
    error: type[Exception]
    root_symlink: str
    unreconciled: str
    unknown_state: str
    storage_symlink: str
    retained_state: str
    unfinished: str
    not_torn_down: str
    reader_claim: str
    lock_held: str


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


# The operator and the selected nodes identify the reservation authority.
# Operators move or extend their POS event while a long campaign runs, which
# can change its id, start and end; every row rechecks that an owned event is
# active and covers the minimum, so those fields are coverage, not authority.
RESERVATION_AUTHORITY = ("owner", "nodes")
RESERVATION_WINDOW = ("id", "start", "end")


def _differences(previous: dict, current: dict, keys: tuple[str, ...]) -> list[str]:
    changes = []
    for key in keys:
        before, after = previous.get(key), current.get(key)
        if key == "nodes":
            before, after = sorted(before or []), sorted(after or [])
        if before != after:
            changes.append(f"{key} {before!r} -> {after!r}")
    return changes


def reservation_changes(previous: dict, current: dict) -> list[str]:
    """Describe how ``current`` is a different reservation from ``previous``."""
    return _differences(previous, current, RESERVATION_AUTHORITY)


def reservation_moves(previous: dict, current: dict) -> list[str]:
    """Describe how the operator moved the same reservation's POS event."""
    return _differences(previous, current, RESERVATION_WINDOW)


def same_reservation(previous: dict, current: dict) -> bool:
    return not reservation_changes(previous, current)


def reservation_changed_message(previous: dict, current: dict) -> str:
    return "operator reservation identity changed during the campaign: " + "; ".join(
        reservation_changes(previous, current)
    )


def write_record(path: Path, value: dict) -> None:
    write_json_atomic(path, value)


def read_record(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError(f"live evidence must be a JSON object: {path.name}")
    return value


# A completed campaign passed every row; a rows-failed campaign ran every row
# and returned the testbed to a clean state after each failure.
TERMINAL_STATUSES = frozenset({"completed", "rows-failed"})


def _ended_with_reimage(record: dict) -> bool:
    results = record.get("row_results")
    return (
        record.get("status") == "rows-failed"
        and isinstance(results, list)
        and bool(results)
        and isinstance(results[-1], dict)
        and results[-1].get("recovery") == "fresh-reimage"
    )


def assert_idle(root: Path, policy: WorkspacePolicy) -> None:
    """Never infer safety from an absent endpoint after an interrupted deployment."""
    if root.is_symlink():
        raise policy.error(policy.root_symlink)
    if (root / "active.json").exists() or (root / "active.json").is_symlink():
        raise policy.error(policy.unreconciled)
    if not root.exists():
        return
    unknown = {path.name for path in root.iterdir()} - {policy.lock_name, "campaigns"}
    if unknown:
        raise policy.error(policy.unknown_state)
    campaigns = root / "campaigns"
    if campaigns.is_symlink():
        raise policy.error(policy.storage_symlink)
    if not campaigns.exists():
        return
    for directory in campaigns.iterdir():
        if directory.is_symlink() or not directory.is_dir():
            raise policy.error(policy.retained_state)
        record = read_record(directory / "campaign.json")
        if (
            record.get("schema") != policy.campaign_schema
            or record.get("status") not in TERMINAL_STATUSES
        ):
            raise policy.error(policy.unfinished)
        endpoint_path = directory / "source/.synthran/active-deployment.json"
        if not (endpoint_path.exists() or endpoint_path.is_symlink()) and (
            _ended_with_reimage(record)
        ):
            # The last row failed before acceptance, so no endpoint was ever
            # published, and its nodes were re-imaged before the campaign ended.
            pass
        elif read_record(endpoint_path).get("status") != "torn-down":
            raise policy.error(policy.not_torn_down)
        if (directory / "source/.synthran/reader-service-claim.json").exists():
            raise policy.error(policy.reader_claim)


@contextmanager
def workspace_lock(root: Path, policy: WorkspacePolicy) -> Iterator[None]:
    """Hold the workspace lock file; another holder makes this fail at once."""
    if root.is_symlink():
        raise policy.error(policy.root_symlink)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    with open_private_lock(root / policy.lock_name) as lock:
        try:
            acquire_exclusive(lock)
        except BlockingIOError as error:
            raise policy.error(policy.lock_held) from error
        yield


@contextmanager
def campaign_lock(root: Path, policy: WorkspacePolicy) -> Iterator[None]:
    """Hold the workspace lock and refuse a workspace that is not idle."""
    with workspace_lock(root, policy):
        assert_idle(root, policy)
        yield
