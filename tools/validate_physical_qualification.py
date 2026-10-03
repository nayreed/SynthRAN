#!/usr/bin/env python3
"""Validate retained physical qualification artifacts without contacting infrastructure."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from synthran.qualification.evidence.physical import (  # noqa: E402
    validate_gate,
    validate_radio_campaign,
)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "campaign",
        type=Path,
        nargs="+",
        help="One radio campaign, or exactly two same-SHA N300/N320 campaigns.",
    )
    args = parser.parse_args()
    try:
        if len(args.campaign) == 1:
            result = validate_radio_campaign(args.campaign[0])
        elif len(args.campaign) == 2:
            result = validate_gate(args.campaign)
        else:
            raise ValueError(
                "physical validation accepts one radio campaign or exactly two campaigns"
            )
        print(json.dumps(result, indent=2, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError) as error:
        raise SystemExit(f"Invalid physical qualification evidence: {error}") from error


if __name__ == "__main__":
    main()
