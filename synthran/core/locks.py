"""Advisory ``flock`` locks on lock files.

This module provides the mechanism only. Lock paths, lifetimes, ordering and
what a held lock protects stay with the module that owns the lock.
"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
from typing import IO


def open_private_lock(path: Path) -> IO[str]:
    """Open a lock file readable only by its owner, refusing a symlink."""

    descriptor = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    return os.fdopen(descriptor, "a+", encoding="utf-8")


def acquire_exclusive(stream: IO[str], *, blocking: bool = False) -> None:
    """Take an exclusive lock; without ``blocking`` a held lock raises
    ``BlockingIOError``."""

    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))


def release(stream: IO[str]) -> None:
    fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
