"""Canonical physical qualification policy and read-only live resource discovery."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any, Callable

import yaml

from synthran.testbed.reservation import r2lab
from synthran.qualification.controller import fixture_for_row
from synthran.qualification.policy.common import reservation_identity
from synthran.qualification.policy.software import check_coverage
from synthran.testbed.candidates import load_matrix
from synthran.core.paths import PACKAGE_ROOT, SOURCE_ROOT
from synthran.core.timeutil import parse_iso_datetime
from synthran.core.validate import require

ROOT = SOURCE_ROOT
POLICY_PATH = PACKAGE_ROOT / "configs/physical-qualification.yml"
CATALOG_PATH = ROOT / "deployment/group_vars/all/ue_catalog.yaml"
CANONICAL_REJECTION = "UERANSIM cannot drive an R2Lab physical radio"
RADIO_UNITS = ("n300", "n320")
READ_ONLY_DISCOVERY_COMMAND = ("pos", "nodes", "list")
RESOURCE_DISCOVERY_SCHEMA = "synthran/physical-resource-discovery/v1"
AUTHORITY_SNAPSHOT_SCHEMA = "synthran/physical-authority-snapshot/v1"


_require = require


def _positive_minutes(value: int) -> int:
    if type(value) is not int or value < 1:
        raise ValueError("minimum remaining coverage must be positive integer minutes")
    return value


def _slice_assignments(ues: list[str], cycle: list[str]) -> dict[str, str]:
    return {name: cycle[index % len(cycle)] for index, name in enumerate(ues)}


def _catalog() -> dict[str, dict[str, Any]]:
    value = yaml.safe_load(CATALOG_PATH.read_text(encoding="utf-8"))
    ues = value.get("ues") if isinstance(value, dict) else None
    _require(isinstance(ues, dict) and bool(ues), "physical UE catalog is unavailable")
    return {str(name): dict(settings) for name, settings in ues.items()}


def physical_rows(radio_unit: str, mode: str, row_id: str = "") -> list[dict[str, Any]]:
    """Select only canonical supported physical rows for one radio campaign."""
    radio = str(radio_unit).lower()
    if radio not in RADIO_UNITS:
        raise ValueError("physical qualification radio_unit must be n300 or n320")
    rows = [
        row
        for row in load_matrix()["rows"]
        if row["platform"] == "r2lab"
        and row["radio_unit"] == radio
        and row["state"] != "unsupported"
    ]
    _require(len(rows) == 6, f"{radio} qualification requires six supported rows")
    _require(
        {row["ran"] for row in rows} == {"oai", "srsran"},
        f"{radio} supported rows must contain only physical-capable RANs",
    )
    if mode == "qualification" and not row_id:
        return rows
    if mode == "debug" and row_id:
        selected = [row for row in rows if row["id"] == row_id]
        if selected:
            return selected
    raise ValueError(
        "use qualification without a row, or debug with one supported row for the selected radio"
    )


def unsupported_rows(radio_unit: str) -> list[dict[str, Any]]:
    """Return the three canonical same-radio physical UERANSIM rejection cells."""
    radio = str(radio_unit).lower()
    if radio not in RADIO_UNITS:
        raise ValueError("physical qualification radio_unit must be n300 or n320")
    rows = [
        row
        for row in load_matrix()["rows"]
        if row["platform"] == "r2lab"
        and row["radio_unit"] == radio
        and row["state"] == "unsupported"
    ]
    _require(len(rows) == 3, f"{radio} qualification requires three unsupported rows")
    for row in rows:
        _require(row["ran"] == "ueransim", "unsupported physical row must be UERANSIM")
        _require(
            row["reason"] == CANONICAL_REJECTION,
            "unsupported physical row reason differs from the canonical rejection",
        )
    return rows


def load_policy(path: str | Path = POLICY_PATH) -> dict[str, Any]:
    """Load non-matrix physical policy and verify it only selects canonical assets."""
    policy = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    _require(
        isinstance(policy, dict) and policy.get("schema_version") == 1,
        "physical qualification policy schema_version must be 1",
    )
    forbidden = {"rows", "cores", "rans", "radios", "radio_units"}
    duplicated = sorted(forbidden & set(policy))
    _require(
        not duplicated,
        "physical qualification policy must not duplicate matrix dimensions: "
        + ", ".join(duplicated),
    )

    profile = policy.get("network_profile")
    _require(
        isinstance(profile, str) and bool(profile.strip()),
        "physical qualification network_profile is required",
    )

    placement = policy.get("placement")
    _require(
        isinstance(placement, dict), "physical qualification placement is required"
    )
    for role in ("core", "ran", "broker"):
        _require(
            isinstance(placement.get(role), str) and bool(placement[role].strip()),
            f"physical qualification placement.{role} is required",
        )
    _require(
        placement["core"] != placement["ran"],
        "physical qualification must exercise split core/RAN placement",
    )

    discovery = policy.get("resource_discovery")
    _require(
        isinstance(discovery, dict),
        "physical qualification resource_discovery is required",
    )
    command = discovery.get("command")
    _require(
        isinstance(command, list) and tuple(command) == READ_ONLY_DISCOVERY_COMMAND,
        "physical resource discovery command must be exactly 'pos nodes list'",
    )

    authority = policy.get("authority")
    _require(
        isinstance(authority, dict), "physical qualification authority is required"
    )
    _require(
        authority.get("provider") == {"mode": "disabled"},
        "physical qualification provider acquisition must be disabled",
    )
    _require(
        authority.get("sop")
        == {"mode": "require-existing", "host_preparation": "bootstrap"},
        "physical qualification SOP authority must be require-existing + bootstrap",
    )
    _require(
        authority.get("r2lab") == {"mode": "require-existing"},
        "physical qualification R2Lab authority must be require-existing",
    )

    r2lab = policy.get("r2lab")
    _require(isinstance(r2lab, dict), "physical qualification r2lab policy is required")
    _require(
        isinstance(r2lab.get("gateway"), str) and bool(r2lab["gateway"].strip()),
        "physical qualification R2Lab gateway is required",
    )

    selection = policy.get("ue_selection")
    _require(
        isinstance(selection, dict), "physical qualification ue_selection is required"
    )
    default = selection.get("default")
    overrides = selection.get("row_overrides", {})
    cycle = selection.get("slice_cycle")
    _require(
        isinstance(default, list)
        and bool(default)
        and len(default) == len(set(default))
        and all(isinstance(name, str) and name for name in default),
        "physical qualification default UE selection must be a unique non-empty list",
    )
    _require(
        isinstance(overrides, dict),
        "physical qualification row_overrides must be a mapping",
    )
    _require(
        isinstance(cycle, list)
        and bool(cycle)
        and all(isinstance(name, str) and name for name in cycle),
        "physical qualification slice_cycle must be non-empty",
    )

    matrix = load_matrix()
    by_id = {row["id"]: row for row in matrix["rows"]}
    supported_ids = {
        row["id"]
        for radio in RADIO_UNITS
        for row in physical_rows(radio, "qualification")
    }
    _require(
        set(overrides) <= supported_ids,
        "physical UE override names a non-supported matrix row",
    )
    contracts = matrix["ue_contracts"]
    catalog = _catalog()
    selected_modes: set[str] = set()
    for row_id in sorted(supported_ids):
        row = by_id[row_id]
        names = overrides.get(row_id, default)
        _require(
            isinstance(names, list)
            and bool(names)
            and len(names) == len(set(names))
            and all(isinstance(name, str) and name for name in names),
            f"physical UE selection for {row_id} must be a unique non-empty list",
        )
        contract = contracts[row["ue_contract"]]
        eligible = set(contract["catalog_profiles"])
        for name in names:
            _require(
                name in eligible, f"{name} is outside the UE contract for {row_id}"
            )
            settings = catalog.get(name)
            _require(settings is not None, f"{name} is absent from the UE catalog")
            _require(
                settings.get("platform") == "r2lab"
                and settings.get("interface") == "wwan0",
                f"{name} is not a physical wwan0 UE",
            )
            mode = str(settings.get("mode", ""))
            _require(
                mode in contract["transport_modes"],
                f"{name} transport {mode!r} is outside the physical UE contract",
            )
            if mode == "mbim":
                _require(
                    settings.get("mbim_session") == 0,
                    f"{name} MBIM qualification requires session 0",
                )
            selected_modes.add(mode)
    _require(
        {"mbim", "qmi"} <= selected_modes,
        "physical policy must schedule at least one MBIM and one QMI witness",
    )
    return policy


def selected_ues(
    row: dict[str, Any], policy: dict[str, Any] | None = None
) -> list[str]:
    policy = policy or load_policy()
    selection = policy["ue_selection"]
    return list(selection.get("row_overrides", {}).get(row["id"], selection["default"]))


def selected_transport_modes(
    row: dict[str, Any], policy: dict[str, Any] | None = None
) -> dict[str, str]:
    policy = policy or load_policy()
    catalog = _catalog()
    return {name: str(catalog[name]["mode"]) for name in selected_ues(row, policy)}


def physical_scenario(
    row: dict[str, Any],
    minimum_remaining_minutes: int,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Materialize a canonical physical live scenario without another support matrix."""
    policy = policy or load_policy()
    canonical = physical_rows(
        str(row.get("radio_unit", "")), "debug", str(row.get("id", ""))
    )[0]
    if row != canonical:
        raise ValueError("physical live row differs from the canonical matrix")
    minutes = _positive_minutes(minimum_remaining_minutes)
    document = fixture_for_row(canonical)
    deployment = document["deployment"]
    ues = selected_ues(canonical, policy)
    deployment["network_profile"] = policy["network_profile"]
    deployment["ues"] = ues
    deployment["ue_slices"] = _slice_assignments(
        ues, list(policy["ue_selection"]["slice_cycle"])
    )
    deployment["nodes"] = dict(policy["placement"])
    deployment["provider"] = dict(policy["authority"]["provider"])
    deployment["reservation"] = {
        **policy["authority"]["sop"],
        "duration_minutes": minutes,
    }
    deployment["r2lab_reservation"] = {
        **policy["authority"]["r2lab"],
        "duration_minutes": minutes,
    }
    deployment["r2lab_ssh"] = {"host": policy["r2lab"]["gateway"]}
    return document


def required_resources(policy: dict[str, Any] | None = None) -> list[str]:
    policy = policy or load_policy()
    placement = policy["placement"]
    return list(
        dict.fromkeys(str(placement[role]) for role in ("core", "ran", "broker"))
    )


def discover_resources(
    policy: dict[str, Any] | None = None,
    *,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> dict[str, Any]:
    """Prove configured SOP resources are currently visible without mutating POS."""
    policy = policy or load_policy()
    command = [str(item) for item in policy["resource_discovery"]["command"]]
    if tuple(command) != READ_ONLY_DISCOVERY_COMMAND:
        raise ValueError("physical resource discovery is not read-only allowlisted")
    completed = runner(
        command,
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise ValueError(f"read-only POS resource discovery failed: {detail}")
    tokens = set(re.findall(r"[A-Za-z0-9][A-Za-z0-9._-]*", completed.stdout))
    required = required_resources(policy)
    missing = [name for name in required if name not in tokens]
    if missing:
        raise ValueError(
            "configured live placement is absent from current POS resources: "
            + ", ".join(missing)
        )
    return {
        "schema": RESOURCE_DISCOVERY_SCHEMA,
        "status": "matched",
        "command": command,
        "placement": dict(policy["placement"]),
        "required_resources": required,
        "discovered_resources": sorted(set(required) & tokens),
        "output_sha256": "sha256:"
        + hashlib.sha256(completed.stdout.encode("utf-8")).hexdigest(),
        "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "remote_mutation_performed": False,
    }


def r2lab_identity(record: dict[str, Any]) -> dict[str, Any]:
    """Return the immutable provider lease identity used for drift detection."""
    lease = record.get("provider_lease")
    if not isinstance(lease, dict):
        raise ValueError("R2Lab evidence has no provider lease")
    keys = ("id", "slice_name", "t_from", "t_until", "start_epoch", "end_epoch")
    identity = {key: lease.get(key) for key in keys}
    if any(value in (None, "") for value in identity.values()):
        raise ValueError("R2Lab provider lease identity is incomplete")
    return identity


def _r2lab_window(
    minimum_remaining_minutes: int, now: dt.datetime | None = None
) -> tuple[str, str, dt.datetime]:
    minutes = _positive_minutes(minimum_remaining_minutes)
    current = now or dt.datetime.now().astimezone()
    if current.tzinfo is None:
        raise ValueError("R2Lab coverage clock must be timezone-aware")
    start = current.replace(minute=(current.minute // 10) * 10, second=0, microsecond=0)
    end = current + dt.timedelta(minutes=minutes)
    return (
        start.strftime("%Y-%m-%dT%H:%M"),
        end.strftime("%Y-%m-%dT%H:%M"),
        current,
    )


def check_r2lab_coverage(
    document: dict[str, Any],
    minimum_remaining_minutes: int,
    preflight_dir: str | Path,
    *,
    previous: dict[str, Any] | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Read-only proof of one owned covering R2Lab lease through the production helper."""
    deployment = document.get("deployment")
    if not isinstance(deployment, dict):
        raise ValueError("physical scenario has no deployment mapping")
    settings = r2lab.access(deployment)
    username = str(settings.get("username", "")).strip()
    if not username:
        raise ValueError("R2Lab username is required for physical qualification")
    identity_file = str(settings.get("identity_file", "")).strip()
    if not identity_file:
        raise ValueError("R2Lab identity file is required for physical qualification")

    start, end, current = _r2lab_window(minimum_remaining_minutes, now)
    directory = Path(preflight_dir).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / "r2lab-preflight.json"
    log = directory / "r2lab-preflight.log"
    known_hosts = directory / "faraday-known-hosts"
    command = [
        sys.executable,
        str(ROOT / "deployment/scripts/reserve_r2lab.py"),
        "--host",
        settings["host"],
        "--username",
        username,
        "--identity-file",
        identity_file,
        "--known-hosts",
        str(known_hosts),
        "--start",
        start,
        "--end",
        end,
        "--output",
        str(output),
        "--log",
        str(log),
        "--mode",
        "require-existing",
    ]
    completed = runner(
        command,
        cwd=ROOT,
        text=True,
        capture_output=True,
        check=False,
        stdin=subprocess.DEVNULL,
        timeout=60,
    )
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise ValueError(f"R2Lab require-existing preflight failed: {detail}")
    try:
        record = json.loads(output.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as error:
        raise ValueError(
            "R2Lab preflight did not retain readable lease evidence"
        ) from error
    if (
        not isinstance(record, dict)
        or record.get("policy_mode") != "require-existing"
        or record.get("status") != "reused"
    ):
        raise ValueError(
            "R2Lab preflight did not prove reused require-existing authority"
        )
    identity = r2lab_identity(record)
    if previous is not None and identity != previous:
        raise ValueError("R2Lab lease identity changed during physical qualification")
    remaining_seconds = float(identity["end_epoch"]) - current.timestamp()
    remaining_minutes = int(remaining_seconds // 60)
    if remaining_minutes < minimum_remaining_minutes:
        raise ValueError(
            "R2Lab lease does not cover the requested minimum remaining window"
        )
    return {
        "identity": identity,
        "remaining_minutes": remaining_minutes,
        "requested_start": start,
        "requested_end": end,
        "verified_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


def _parse_timestamp(value: object) -> dt.datetime:
    if not isinstance(value, str) or not value:
        raise ValueError("reservation timestamp is missing")
    parsed = parse_iso_datetime(value)
    if parsed.tzinfo is None:
        raise ValueError("reservation timestamp must be timezone-aware")
    return parsed.astimezone(dt.timezone.utc)


def authority_snapshot(
    document: dict[str, Any],
    minimum_remaining_minutes: int,
    preflight_dir: str | Path,
    *,
    previous: dict[str, Any] | None = None,
    r2lab_runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    now: dt.datetime | None = None,
) -> dict[str, Any]:
    """Prove both scarce-resource authorities and their overlap without acquisition."""
    minutes = _positive_minutes(minimum_remaining_minutes)
    previous = previous or {}
    pos_record = check_coverage(document, previous=previous.get("pos"))
    pos = reservation_identity(pos_record)
    r2 = check_r2lab_coverage(
        document,
        minutes,
        preflight_dir,
        previous=previous.get("r2lab"),
        runner=r2lab_runner,
        now=now,
    )
    current = now or dt.datetime.now(dt.timezone.utc)
    if current.tzinfo is None:
        raise ValueError("coverage clock must be timezone-aware")
    current = current.astimezone(dt.timezone.utc)
    pos_remaining = int((_parse_timestamp(pos["end"]) - current).total_seconds() // 60)
    overlap = min(pos_remaining, int(r2["remaining_minutes"]))
    if overlap < minutes:
        raise ValueError(
            "POS/R2Lab authority overlap does not cover the requested minimum"
        )
    return {
        "schema": AUTHORITY_SNAPSHOT_SCHEMA,
        "status": "ready",
        "minimum_remaining_minutes": minutes,
        "pos": pos,
        "r2lab": r2["identity"],
        "remaining_minutes": {
            "pos": pos_remaining,
            "r2lab": int(r2["remaining_minutes"]),
            "overlap": overlap,
        },
        "verified_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "remote_mutation_performed": False,
    }
