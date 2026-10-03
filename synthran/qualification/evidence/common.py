"""Helpers shared by the artifact-only software and physical evidence validators."""

from __future__ import annotations

from contextlib import chdir
import datetime as dt
from pathlib import Path
import tempfile
from typing import Any

import yaml

from synthran.core.paths import SOURCE_ROOT
from synthran.core.timeutil import parse_iso_datetime
from synthran.core.validate import require
from synthran.testbed.inventory import resolve_network_profile, resolve_topology
from synthran.testbed.scenario import load_scenario
from synthran.testbed.state import (
    build_manifest,
    build_ue_map,
    content_hash,
    resolve_user_plane_targets,
)


def aware_timestamp(value: str) -> dt.datetime:
    """Parse an evidence timestamp that must carry its timezone."""
    result = parse_iso_datetime(value)
    require(result.tzinfo is not None, "evidence timestamp must include timezone")
    return result


def canonical_deployment(document: dict[str, Any], prefix: str) -> dict[str, Any]:
    """The sealed deployment section a canonical live scenario resolves to.

    The scenario is loaded and resolved by the production loader from a
    temporary file. The checkout-relative defaults of the network profile, UE
    catalog and topology resolve against the source checkout, which is the
    working directory for the duration of the call.
    """
    with (
        tempfile.TemporaryDirectory(prefix=prefix) as tmp,
        chdir(SOURCE_ROOT),
    ):
        path = Path(tmp) / "scenario.yml"
        path.write_text(yaml.safe_dump(document), encoding="utf-8")
        loaded = load_scenario(path, deployment_only=True)
        deployment = loaded["deployment"]
        profile, _ = resolve_network_profile(deployment)
        topology = resolve_topology(deployment)
        ues = resolve_user_plane_targets(
            loaded, profile, build_ue_map(loaded, profile), topology
        )
        selected = build_manifest(loaded, profile, ues, topology)["deployment"]
        for key in ("ansible_vars", "host_vars"):
            selected[f"{key}_hash"] = content_hash(selected.pop(key, {}))
        return selected
