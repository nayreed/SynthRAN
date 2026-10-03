"""JSON documents: one text format, label-based object reads, durable writes."""

from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import secrets
from typing import Any

# Filesystems that cannot flush a directory report one of these.
_UNSUPPORTED_SYNC = {errno.EINVAL, errno.ENOTSUP, errno.EBADF}


def dumps_document(value: Any) -> str:
    """Indented, key-sorted JSON text with a trailing newline."""

    return json.dumps(value, indent=2, sort_keys=True) + "\n"


def read_json_object(
    path: str | Path, label: str, *, error: type[Exception] = ValueError
) -> dict[str, Any]:
    """Read a JSON object, reporting failures as ``error`` named by ``label``."""

    path = Path(path)
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise error(f"{label} is missing: {path}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise error(f"{label} is unreadable: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise error(f"{label} must be a JSON object: {path}")
    return value


def sync_directory(directory: Path) -> None:
    """Flush a directory entry change; skipped where the filesystem cannot."""

    descriptor = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    except OSError as exc:
        if exc.errno not in _UNSUPPORTED_SYNC:
            raise
    finally:
        os.close(descriptor)


def _create_temporary(path: Path) -> tuple[int, Path]:
    for _ in range(100):
        temporary = path.with_name(f"{path.name}.{secrets.token_hex(8)}.tmp")
        try:
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
            return os.open(temporary, flags, 0o666), temporary
        except FileExistsError:
            continue
    raise FileExistsError(f"no unused temporary name next to {path}")


def write_bytes_atomic(path: Path, data: bytes, *, parents: bool = True) -> None:
    """Durably replace ``path`` with ``data``.

    The bytes go to a new, uniquely named file in the same directory, which is
    flushed to disk and then renamed over ``path``; the directory entry is
    flushed afterwards. A failed write removes its temporary file and leaves
    any previous ``path`` untouched. New files get the process umask, like
    ordinary file creation.
    """

    if parents:
        path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporary = _create_temporary(path)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    sync_directory(path.parent)


def write_text_atomic(path: Path, text: str, *, parents: bool = True) -> None:
    """Durably replace ``path`` with UTF-8 ``text``."""

    write_bytes_atomic(path, text.encode("utf-8"), parents=parents)


def write_json_atomic(path: Path, value: Any, *, parents: bool = True) -> None:
    """Durably replace ``path`` with ``dumps_document(value)``."""

    write_text_atomic(path, dumps_document(value), parents=parents)
