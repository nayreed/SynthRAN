"""JSON documents: one text format, label-based object reads, atomic writes."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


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


def _temporary(path: Path) -> Path:
    return path.with_name(path.name + ".tmp")


def write_bytes_atomic(path: Path, data: bytes) -> None:
    """Replace ``path`` with ``data`` through a sibling temporary file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary(path)
    temporary.write_bytes(data)
    os.replace(temporary, path)


def write_text_atomic(path: Path, text: str) -> None:
    """Replace ``path`` with UTF-8 ``text`` through a sibling temporary file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary(path)
    temporary.write_text(text, encoding="utf-8")
    os.replace(temporary, path)


def write_json_atomic(path: Path, value: Any, *, durable: bool = False) -> None:
    """Atomically write ``dumps_document(value)``; flush to disk if ``durable``."""

    if not durable:
        write_text_atomic(path, dumps_document(value))
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = _temporary(path)
    with temporary.open("w", encoding="utf-8") as stream:
        stream.write(dumps_document(value))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
