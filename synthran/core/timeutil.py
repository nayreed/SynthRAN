"""UTC timestamps and the shared ISO-8601 parse step."""

from __future__ import annotations

import datetime as dt


def utc_now_iso() -> str:
    """Current time as a timezone-aware UTC ISO-8601 string."""

    return dt.datetime.now(dt.timezone.utc).isoformat()


def parse_iso_datetime(value: str) -> dt.datetime:
    """Parse ISO-8601 text, accepting a ``Z`` UTC designator.

    The result keeps the input's offset and may be naive; callers own their
    timezone, conversion and freshness rules.
    """

    return dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
