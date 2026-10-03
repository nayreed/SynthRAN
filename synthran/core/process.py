"""External commands: captured text execution and shareable failure text."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
import os
from pathlib import Path
import subprocess

REDACTED = "<redacted>"


def run_text(
    argv: Sequence[str],
    *,
    cwd: str | Path | None = None,
    env: Mapping[str, str] | None = None,
    stdin: int | None = None,
    input: str | None = None,
    timeout: float | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``argv`` with text stdout/stderr captured and no exit-status check.

    ``stdin`` is inherited unless the caller passes ``subprocess.DEVNULL`` or
    provides ``input``.
    """

    return subprocess.run(
        list(argv),
        cwd=cwd,
        env=env,
        stdin=stdin,
        input=input,
        timeout=timeout,
        capture_output=True,
        text=True,
        check=False,
    )


def environment_values(names: Iterable[str]) -> list[str]:
    """Non-empty values of the named environment variables, in order."""

    return [value for name in names if (value := os.environ.get(name))]


def redact(text: str, secrets: Iterable[str]) -> str:
    """Replace every occurrence of each non-empty secret, in the given order."""

    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    return text


def record_failure(
    error: BaseException, write: Callable[..., object], *args: object
) -> None:
    """Call ``write(*args)`` for failure evidence without replacing ``error``.

    A failed write is attached to ``error`` as a note, so the original failure
    keeps its own type and traceback and any remaining cleanup still runs.
    """

    try:
        write(*args)
    except Exception as write_error:
        error.add_note(f"failure evidence could not be written: {write_error}")
