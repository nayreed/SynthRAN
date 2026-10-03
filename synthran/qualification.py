"""Canonical deployment candidates and honest qualification claims."""

from __future__ import annotations

import argparse
import itertools
import json
from typing import Any

import yaml
from jsonschema import Draft202012Validator

from .core.paths import PACKAGE_ROOT

CONFIGS = PACKAGE_ROOT / "configs"
LEVELS = (
    "source-qualified",
    "controller-qualified",
    "software-qualified",
    "physical-qualified",
)


def validate_matrix(document: Any) -> dict:
    """Validate shape, complete candidate coverage, backend and evidence policy."""
    schema = json.loads(
        (CONFIGS / "deployment-matrix.schema.json").read_text(encoding="utf-8")
    )
    Draft202012Validator(schema).validate(document)
    rows = document["rows"]
    identities = [row["id"] for row in rows]
    coordinates = [(row["core"], row["ran"], row["radio_unit"]) for row in rows]
    properties = schema["properties"]["rows"]["items"]["properties"]
    expected = set(
        itertools.product(
            *(properties[k]["enum"] for k in ("core", "ran", "radio_unit"))
        )
    )
    if len(set(identities)) != len(rows) or len(set(coordinates)) != len(rows):
        raise ValueError("matrix IDs and deployment coordinates must be unique")
    if set(coordinates) != expected:
        raise ValueError("matrix must enumerate every core/RAN/radio candidate")
    for row in rows:
        physical = row["radio_unit"] != "rfsim"
        platform = "r2lab" if physical else "rfsim"
        identity = f"{row['core']}-{row['ran']}-{platform}"
        if physical:
            identity += "-" + row["radio_unit"]
        if row["platform"] != platform or row["id"] != identity:
            raise ValueError(f"matrix coordinate/ID mismatch: {row['id']}")
        contract = document["ue_contracts"].get(row["ue_contract"])
        backend = {"oai": "oai-nr-ue", "srsran": "srsue", "ueransim": "ueransim-ue"}[
            row["ran"]
        ]
        if physical:
            backend = "r2lab-modem"
        if (
            not contract
            or contract["platform"] != platform
            or contract["backend"] != backend
        ):
            raise ValueError(f"wrong UE backend contract: {row['id']}")
        invalid = physical and row["ran"] == "ueransim"
        if invalid and (
            row["state"] != "unsupported" or row["required_live_evidence"] != "none"
        ):
            raise ValueError("UERANSIM cannot drive an R2Lab physical radio")
        if invalid and row["required_contracts"] != ["pre-mutation-rejection"]:
            raise ValueError("invalid physical rows require pre-mutation rejection")
        required_contracts = set(properties["required_contracts"]["items"]["enum"]) - {
            "pre-mutation-rejection"
        }
        if not invalid and set(row["required_contracts"]) != required_contracts:
            raise ValueError(f"incomplete source contract suite: {row['id']}")
        target = "physical-qualified" if physical else "software-qualified"
        evidence_class = "r2lab-" + row["radio_unit"] if physical else "sop-rfsim"
        if row["intended_qualification"] != target:
            raise ValueError(f"wrong qualification target: {row['id']}")
        if not invalid and row["required_live_evidence"] != evidence_class:
            raise ValueError(f"wrong live evidence class: {row['id']}")
        if row["state"] in LEVELS:
            required = LEVELS[: LEVELS.index(row["state"]) + 1]
            # Physical paths need source/controller and physical proof, not a
            # different software-radio deployment as an implicit prerequisite.
            if physical:
                required = tuple(
                    level for level in required if level != "software-qualified"
                )
            if not physical and row["state"] == "physical-qualified":
                raise ValueError("software radio cannot claim physical qualification")
            if physical and row["state"] == "software-qualified":
                raise ValueError(
                    "physical radio cannot claim software-radio qualification"
                )
            evidence_levels = {item["level"] for item in row["evidence"]}
            if not set(required) <= evidence_levels:
                raise ValueError(
                    f"qualification claim lacks evidence references: {row['id']}"
                )
            if len({item["source_sha"] for item in row["evidence"]}) != 1:
                raise ValueError(
                    f"qualification evidence mixes source revisions: {row['id']}"
                )
    return document


def load_matrix() -> dict:
    return validate_matrix(
        yaml.safe_load((CONFIGS / "deployment-matrix.yml").read_text(encoding="utf-8"))
    )


def deployment_row_by_id(row_id: str) -> dict:
    """Select one canonical row by stable matrix ID."""
    if not isinstance(row_id, str) or not row_id.strip():
        raise ValueError("deployment matrix row ID must be a non-empty string")
    selected = row_id.strip()
    for row in load_matrix()["rows"]:
        if row["id"] == selected:
            return row
    raise ValueError(f"unknown deployment matrix row: {selected}")


def github_matrix() -> dict:
    """Return the canonical Actions matrix with fixture requirements per row."""
    include = []
    for row in load_matrix()["rows"]:
        unsupported = row["state"] == "unsupported"
        include.append(
            {
                "id": row["id"],
                "core": row["core"],
                "ran": row["ran"],
                "platform": row["platform"],
                "radio_unit": row["radio_unit"],
                "ue_contract": row["ue_contract"],
                "expected": "reject" if unsupported else "qualify",
                "needs_reference": not unsupported,
                "needs_open5gs": not unsupported and row["core"] == "open5gs",
                "needs_free5gc": not unsupported and row["core"] == "free5gc",
                "needs_ueransim_chart": (
                    not unsupported
                    and row["ran"] == "ueransim"
                    and row["core"] in {"oai", "free5gc"}
                ),
                "needs_srsran_chart": not unsupported and row["ran"] == "srsran",
                "needs_oai_helper": (
                    not unsupported and (row["core"] == "oai" or row["ran"] == "oai")
                ),
                "needs_oai_charts": (
                    not unsupported and (row["core"] == "oai" or row["ran"] == "oai")
                ),
            }
        )
    return {"include": include}


def deployment_row(
    core: str, ran: str, platform: str, radio: str | None = None
) -> dict:
    """Select a declared coordinate; never infer a higher qualification state."""
    selected_radio = "rfsim" if platform == "rfsim" else radio
    for row in load_matrix()["rows"]:
        if (row["core"], row["ran"], row["platform"], row["radio_unit"]) == (
            core,
            ran.lower(),
            platform,
            selected_radio,
        ):
            return row
    raise ValueError("deployment coordinate is absent from the qualification matrix")


def require_candidate(
    core: str, ran: str, platform: str, radio: str | None = None
) -> dict:
    row = deployment_row(core, ran, platform, radio)
    if row["state"] in {"unsupported", "deferred"}:
        raise ValueError(row["reason"])
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--github-matrix", action="store_true")
    selection.add_argument("--row-id")
    args = parser.parse_args()
    if args.github_matrix:
        print(json.dumps(github_matrix()))
    elif args.row_id:
        print(json.dumps(deployment_row_by_id(args.row_id), indent=2))
    else:
        print(json.dumps(load_matrix(), indent=2))


if __name__ == "__main__":
    main()
