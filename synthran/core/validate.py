"""Small validation primitives whose failures are ``ValueError``."""

from __future__ import annotations

from typing import Any


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def require_mapping(value: Any, label: str) -> dict[str, Any]:
    """Return ``value`` itself when it is a dict; it is not copied."""

    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a mapping")
    return value
