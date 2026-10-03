"""Canonical JSON bytes and SHA-256 digests used by sealed identities.

Each caller keeps its own established contract: whether non-finite floats are
accepted, whether a trailing newline is part of the bytes, and whether a digest
carries the ``sha256:`` prefix.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

PREFIX = "sha256:"
_BLOCK_SIZE = 1024 * 1024


def canonical_json(value: Any, *, allow_nan: bool) -> bytes:
    """Sorted, compact, ASCII-escaped JSON bytes without a trailing newline."""

    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), allow_nan=allow_nan
    ).encode("utf-8")


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def content_hash(value: Any) -> str:
    """Prefixed digest of canonical JSON; NaN and Infinity are accepted."""

    return PREFIX + sha256_hex(canonical_json(value, allow_nan=True))


def file_sha256(path: Path) -> str:
    """Bare hexadecimal SHA-256 of a file, read in fixed-size blocks."""

    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(_BLOCK_SIZE), b""):
            digest.update(block)
    return digest.hexdigest()
