#!/usr/bin/env python3
"""Validate retained software campaign artifacts without contacting infrastructure."""

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from synthran.qualification.evidence.software import validate_campaign  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("campaign", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(validate_campaign(args.campaign), indent=2, sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError) as error:
        raise SystemExit(f"Invalid live campaign evidence: {error}") from error


if __name__ == "__main__":
    main()
