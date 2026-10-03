#!/usr/bin/env python3
"""Opt-in post-run S3 archival for a completed SynthRAN result directory."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

from synthran.results.archive import archive_directory
from synthran.core.errors import run_command


def _git_revision() -> str:
    p = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        text=True,
        capture_output=True,
        check=False,
    )
    return p.stdout.strip() if p.returncode == 0 else "unknown"


def _main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(
        prog="synthran results archive", description=__doc__
    )
    parser.add_argument("path", type=Path, help="result directory to archive")
    parser.add_argument("--alias", default=os.getenv("SYNTHRAN_ARCHIVE_ALIAS"))
    parser.add_argument("--bucket", default=os.getenv("SYNTHRAN_ARCHIVE_BUCKET"))
    parser.add_argument("--prefix", default=os.getenv("SYNTHRAN_ARCHIVE_PREFIX"))
    parser.add_argument("--collection-id", required=True)
    parser.add_argument("--source-revision")
    parser.add_argument("--remote-suffix", default="result")
    args = parser.parse_args(argv)

    root = args.path.expanduser().resolve()
    if not root.is_dir():
        parser.error(f"result directory does not exist: {root}")
    if not args.alias or not args.bucket or not args.prefix:
        parser.error(
            "--alias, --bucket and --prefix are required "
            "(or set SYNTHRAN_ARCHIVE_ALIAS/BUCKET/PREFIX)"
        )

    source_revision = args.source_revision or _git_revision()

    result = archive_directory(
        root,
        settings={
            "enabled": True,
            "backend": "s3",
            "alias": args.alias,
            "bucket": args.bucket,
            "prefix": args.prefix,
            "remote_verify": True,
        },
        collection_id=args.collection_id,
        archive_kind="result-directory",
        archive_id=root.name,
        phase="post-run",
        source_revision=str(source_revision),
        remote_suffix=args.remote_suffix,
    )
    print(json.dumps(result, indent=2, sort_keys=True))


def main(argv: list[str] | None = None) -> None:
    """Run the command; an expected failure is reported in one line."""
    return run_command(lambda: _main(argv), program="synthran results archive")


if __name__ == "__main__":
    main()
