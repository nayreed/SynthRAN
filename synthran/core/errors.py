"""Failure metadata, failure records and the command-line failure boundary.

Package exception classes add ``SynthranError`` next to their existing
``RuntimeError`` or ``ValueError`` base, so every existing ``except`` clause
keeps matching. Metadata is attached to any exception without changing its
type: ``annotate`` and ``failure_stage`` record the stage, an optional code and
an evidence reference, and the innermost stage wins. ``failure_detail`` turns
an exception into the versioned ``detail`` object that failure records carry
next to their existing fields, and ``read_failure`` reads a record with or
without that object.

``run_command`` is the boundary of a command-line entrypoint: an expected
failure is reported as one ``<program>: error: <message>`` line on stderr with
exit status 1, while unexpected exceptions keep their traceback. Diagnostics
use the ``synthran`` logger on stderr; ``SYNTHRAN_LOG_LEVEL=DEBUG`` adds the
traceback of a reported failure. Messages are redacted before they are shown.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
import logging
import os
import sys
from types import TracebackType
from typing import Any, TypeVar

from synthran.core.process import environment_values, redact

FAILURE_DETAIL_SCHEMA = "synthran/failure-detail/v1"
# Environment variables whose values never appear in a shown or recorded message.
CREDENTIAL_ENVIRONMENT = (
    "GITHUB_TOKEN",
    "POS_PASSWORD",
    "POS_TOKEN",
    "R2LAB_IDENTITY_FILE",
    "R2LAB_PASSWORD",
    "R2LAB_USERNAME",
)
LOG_LEVEL_ENVIRONMENT = "SYNTHRAN_LOG_LEVEL"
LOGGER = logging.getLogger("synthran")

_STAGE = "synthran_stage"
_CODE = "synthran_code"
_EVIDENCE = "synthran_evidence"

ErrorT = TypeVar("ErrorT", bound=BaseException)
ResultT = TypeVar("ResultT")


class SynthranError(Exception):
    """An expected operational failure raised by SynthRAN code."""


def safe_text(text: str) -> str:
    """``text`` without the values of the credential environment variables."""

    return redact(text, environment_values(CREDENTIAL_ENVIRONMENT))


def annotate(
    error: ErrorT,
    *,
    stage: str,
    code: str | None = None,
    evidence: str | None = None,
) -> ErrorT:
    """Record where ``error`` happened unless an inner boundary already did."""

    if getattr(error, _STAGE, None) is None:
        setattr(error, _STAGE, stage)
        setattr(error, _CODE, code)
        setattr(error, _EVIDENCE, evidence)
    return error


@contextmanager
def failure_stage(
    stage: str, *, code: str | None = None, evidence: str | None = None
) -> Iterator[None]:
    """Annotate any exception leaving the block with ``stage``; never replace it."""

    try:
        yield
    except Exception as error:
        annotate(error, stage=stage, code=code, evidence=evidence)
        raise


def stage_of(error: BaseException) -> str | None:
    value = getattr(error, _STAGE, None)
    return value if isinstance(value, str) else None


def raised_in(error: BaseException) -> str | None:
    """The innermost package module on the traceback of ``error``."""

    found = None
    traceback: TracebackType | None = error.__traceback__
    while traceback is not None:
        name = traceback.tb_frame.f_globals.get("__name__")
        if isinstance(name, str) and (
            name == "synthran" or name.startswith("synthran.")
        ):
            found = name
        traceback = traceback.tb_next
    return found


def _qualified(error: BaseException) -> str:
    kind = type(error)
    return f"{kind.__module__}.{kind.__qualname__}"


def failure_detail(error: BaseException) -> dict[str, Any]:
    """The versioned, redacted description of ``error`` for a failure record."""

    detail: dict[str, Any] = {
        "schema": FAILURE_DETAIL_SCHEMA,
        "type": _qualified(error),
        "message": safe_text(str(error)),
        "stage": stage_of(error),
        "code": getattr(error, _CODE, None),
        "evidence": getattr(error, _EVIDENCE, None),
        "raised_in": raised_in(error),
    }
    cause = error.__cause__
    if cause is None and not error.__suppress_context__:
        cause = error.__context__
    if cause is not None:
        detail["cause"] = {
            "type": _qualified(cause),
            "message": safe_text(str(cause)),
            "raised_in": raised_in(cause),
        }
    return detail


def read_failure(record: Mapping[str, Any]) -> dict[str, Any]:
    """The failure detail of ``record``.

    ``record`` is the mapping that holds the failure: a reader-service failure
    record, a campaign ``failure`` object or a reservation ``failure`` object.
    A record without ``detail``, such as the acceptance and teardown records
    the shell scripts write, is described by its own fields
    (``type``/``message``, ``phase``/``reason`` or ``status``/``error``).
    """

    detail = record.get("detail")
    if isinstance(detail, Mapping) and detail.get("schema") == FAILURE_DETAIL_SCHEMA:
        return dict(detail)
    message = record.get("message", record.get("reason", record.get("error")))
    return {
        "schema": FAILURE_DETAIL_SCHEMA,
        "type": record.get("type"),
        "message": None if message is None else str(message),
        "stage": record.get("stage", record.get("phase")),
        "code": None,
        "evidence": None,
        "raised_in": None,
    }


class _RedactingFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return safe_text(super().format(record))


def configure_diagnostics() -> logging.Logger:
    """Send ``synthran`` diagnostics to stderr at ``SYNTHRAN_LOG_LEVEL``."""

    if not any(
        isinstance(handler.formatter, _RedactingFormatter)
        for handler in LOGGER.handlers
    ):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(
            _RedactingFormatter("%(name)s: %(levelname)s: %(message)s")
        )
        LOGGER.addHandler(handler)
        LOGGER.propagate = False
    level = os.environ.get(LOG_LEVEL_ENVIRONMENT, "WARNING").upper()
    LOGGER.setLevel(getattr(logging, level, logging.WARNING))
    return LOGGER


EXPECTED_FAILURES: tuple[type[BaseException], ...] = (
    SynthranError,
    ValueError,
    OSError,
)


def run_command(
    main: Callable[[], ResultT],
    *,
    program: str,
    expected: tuple[type[BaseException], ...] = EXPECTED_FAILURES,
) -> ResultT:
    """Run a command entrypoint and report an expected failure in one line.

    The exit status of a reported failure is 1, as for an uncaught exception,
    and the original exception stays the cause of the ``SystemExit``.
    """

    logger = configure_diagnostics()
    try:
        return main()
    except expected as error:
        logger.debug("%s failed", program, exc_info=error)
        raise SystemExit(f"{program}: error: {safe_text(str(error))}") from error
