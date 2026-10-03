"""Canonical deployment candidates and honest qualification claims."""

from __future__ import annotations

import argparse
import json

from synthran.testbed.candidates import deployment_row_by_id, load_matrix
from synthran.core.errors import run_command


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


def _main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="synthran qualify matrix", description=__doc__
    )
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--github-matrix", action="store_true")
    selection.add_argument("--row-id")
    args = parser.parse_args(argv)
    if args.github_matrix:
        print(json.dumps(github_matrix()))
    elif args.row_id:
        print(json.dumps(deployment_row_by_id(args.row_id), indent=2))
    else:
        print(json.dumps(load_matrix(), indent=2))


def main(argv: list[str] | None = None) -> None:
    """Run the command; an expected failure is reported in one line."""
    return run_command(lambda: _main(argv), program="synthran qualify matrix")


if __name__ == "__main__":
    main()
