"""Validation shared by reader planning, execution and evidence consumers."""

from datetime import datetime, timezone
from synthran.deployment_state import content_hash


def check_hash(document, field, *, excluded=()):
    if not isinstance(document, dict) or document.get(field) != content_hash(
        {key: value for key, value in document.items() if key not in (field, *excluded)}
    ):
        raise ValueError(f"{field} integrity check failed")


def require_fresh(timestamp, *, now=None, max_age_seconds=120):
    try:
        observed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        if observed.tzinfo is None:
            raise ValueError("timestamp requires timezone")
        age = ((now or datetime.now(timezone.utc)) - observed).total_seconds()
    except (AttributeError, TypeError, ValueError) as exc:
        raise ValueError("observation timestamp is invalid") from exc
    if not 0 <= age <= max_age_seconds:
        raise ValueError("observation is stale or in the future")
