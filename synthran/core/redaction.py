"""Redaction of structured data before it is written as shareable evidence."""

from __future__ import annotations

import copy
import re
from typing import Any


def redacted(data: dict[Any, Any]) -> dict[Any, Any]:
    """Deep copy ``data`` without secret-like values or the local source location.

    Values under keys that name a password, secret, token, credential, private
    key, full key or OPc are replaced by ``<redacted>`` at every depth. The
    top-level ``_source_directory`` that the scenario loader records is dropped.
    """

    clean = copy.deepcopy(data)
    clean.pop("_source_directory", None)
    secret = re.compile(
        r"password|secret|token|credential|private_key|full_key|(?:^|_)opc(?:$|_)",
        re.I,
    )

    def walk(value: Any) -> Any:
        if isinstance(value, dict):
            return {
                k: ("<redacted>" if secret.search(str(k)) else walk(v))
                for k, v in value.items()
            }
        if isinstance(value, list):
            return [walk(v) for v in value]
        return value

    result: dict[Any, Any] = walk(clean)
    return result
