"""Command-line live deployment evidence validator.

Compatibility entrypoint for ``python -m synthran.testbed.acceptance validate-evidence``.
"""

from __future__ import annotations

import argparse

from synthran.testbed import acceptance
from synthran.testbed.acceptance import validate_live_evidence

__all__ = ["main", "validate_live_evidence"]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m synthran.deployment_evidence")
    parser.add_argument("--candidate", required=True)
    parser.add_argument("--evidence", required=True)
    parser.add_argument("--max-age-seconds", type=int, default=300)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _parser().parse_args(argv)
    acceptance.main(
        [
            "validate-evidence",
            f"--candidate={args.candidate}",
            f"--evidence={args.evidence}",
            f"--max-age-seconds={args.max_age_seconds}",
        ]
    )


if __name__ == "__main__":
    main()
