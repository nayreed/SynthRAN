"""Live progress lines and the job summary of one campaign.

Every phase change prints a timestamped line naming the row and the time the
previous phase took. Under GitHub Actions a failure is also raised as an error
annotation, and the row table is appended to the job summary when the step
provides ``GITHUB_STEP_SUMMARY``. The lines go to standard output, the stream
``deploy.sh`` and ``teardown.sh`` inherit, and are flushed before either runs.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
import datetime as dt
import os
from pathlib import Path
import sys
import time
from typing import Any, TextIO


def _actions() -> bool:
    return os.environ.get("GITHUB_ACTIONS") == "true"


def _escape(text: str) -> str:
    return text.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")


def duration(seconds: float) -> str:
    whole = int(seconds)
    hours, rest = divmod(whole, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {secs:02d}s"
    if minutes:
        return f"{minutes}m {secs:02d}s"
    return f"{secs}s"


def _elapsed(started: object, finished: object) -> str:
    try:
        begin = dt.datetime.fromisoformat(str(started))
        end = dt.datetime.fromisoformat(str(finished))
    except ValueError:
        return ""
    return duration((end - begin).total_seconds())


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


@dataclass
class RowReport:
    row_id: str
    started: float
    phase: str = ""
    finished: float | None = None
    result: str = "running"
    run_id: str = ""
    phases: list[tuple[str, float]] = field(default_factory=list)


class Console:
    """Prints phase changes and keeps the per-row outcome for the summary."""

    def __init__(
        self,
        title: str,
        rows: tuple[str, ...] = (),
        *,
        output: TextIO | None = None,
        clock=time.monotonic,
    ) -> None:
        self.title = title
        self.rows = rows
        self.output = output
        self.clock = clock
        self.started = clock()
        self.phase = ""
        self.phase_started = self.started
        self.reports: dict[str, RowReport] = {}
        self.current: RowReport | None = None
        self.facts: list[tuple[str, str]] = []

    def _print(self, text: str) -> None:
        print(text, file=self.output or sys.stdout, flush=True)

    def _stamp(self) -> str:
        return dt.datetime.now(dt.timezone.utc).strftime("%H:%M:%S")

    def _position(self, row_id: str) -> str:
        if row_id in self.rows:
            return f"Row {self.rows.index(row_id) + 1}/{len(self.rows)} {row_id}"
        return f"Row {row_id}"

    def begin(self, facts: list[tuple[str, str]]) -> None:
        self.facts = facts
        rule = "=" * 72
        self._print(rule)
        self._print(self.title)
        for name, value in facts:
            self._print(f"  {name}: {value}")
        if self.rows:
            self._print(f"  rows ({len(self.rows)}): {', '.join(self.rows)}")
        self._print(rule)

    def enter(self, phase: str, row_id: str | None) -> None:
        now = self.clock()
        if self.current is not None and self.current.finished is not None:
            if row_id == self.current.row_id:
                row_id = None
        previous = ""
        if self.phase:
            spent = now - self.phase_started
            previous = f"  ({self.phase} took {duration(spent)})"
            if self.current is not None and self.current.finished is None:
                self.current.phases.append((self.phase, spent))
        if row_id and (self.current is None or self.current.row_id != row_id):
            self.current = self.reports[row_id] = RowReport(row_id, now)
            self._print("")
            self._print(f"---- {self._position(row_id)} " + "-" * 40)
        if row_id is None:
            self.current = None
        if self.current is not None:
            self.current.phase = phase
        self.phase = phase
        self.phase_started = now
        where = f"{self._position(row_id)} > " if row_id else ""
        self._print(f"[{self._stamp()}] {where}{phase}{previous}")

    def note(self, text: str) -> None:
        self._print(f"[{self._stamp()}]   {text}")

    @contextmanager
    def section(self, title: str) -> Iterator[None]:
        """Fold the output of a command that prints no log groups of its own."""
        if not _actions():
            yield
            return
        self._print(f"::group::{_escape(title)}")
        try:
            yield
        finally:
            self._print("::endgroup::")

    def row_done(self, run_id: str) -> None:
        if self.current is None:
            return
        now = self.clock()
        self.current.phases.append((self.phase, now - self.phase_started))
        self.current.finished = now
        self.current.result = "torn down"
        self.current.run_id = run_id
        message = (
            f"{self._position(self.current.row_id)} accepted, torn down and "
            f"retained in {duration(now - self.current.started)} (run {run_id})"
        )
        self._print(f"[{self._stamp()}] {message}")
        self._annotate("notice", message)

    def row_failed(self, row_id: str, phase: str, reason: str, recovery: str) -> None:
        """A failed row whose testbed was cleaned; the campaign continues."""
        report = self.reports.get(row_id)
        if report is not None and report.finished is None:
            report.finished = self.clock()
            report.result = f"failed in {phase}"
        cleanup = (
            "nodes re-imaged" if recovery == "fresh-reimage" else "deployment torn down"
        )
        message = (
            f"{self._position(row_id)} failed in phase {phase}: {reason} "
            f"({cleanup}; the next row still runs)"
        )
        self._print(f"[{self._stamp()}] {message}")
        self._annotate("error", message)

    def not_run(self, row_id: str, message: str) -> None:
        self._print(f"[{self._stamp()}] {self._position(row_id)}: {message}")
        self._annotate("error", f"{self._position(row_id)}: {message}")

    def _annotate(self, level: str, message: str) -> None:
        if _actions():
            self._print(f"::{level} title={_escape(self.title)}::{_escape(message)}")

    def failed(
        self, phase: str, row_id: str | None, reason: str, *, summary: bool = True
    ) -> None:
        where = f"{self._position(row_id)}, " if row_id else ""
        message = f"{self.title} failed in {where}phase {phase}: {reason}"
        report = self.reports.get(row_id or "")
        if report is not None and report.finished is None:
            now = self.clock()
            report.phases.append((phase, now - self.phase_started))
            report.finished = now
            report.result = f"failed in {phase}"
        if _actions():
            self._print(f"::error title={_escape(self.title)}::{_escape(message)}")
        else:
            self._print(message)
        if summary:
            self._summary("failed", f"Failed in {where}phase `{phase}`: {reason}")

    def completed(self, validation: dict[str, Any]) -> None:
        status = str(validation.get("status", "completed"))
        self._print(
            f"[{self._stamp()}] {self.title} {status} in "
            f"{duration(self.clock() - self.started)}"
        )
        self._summary(status, "")

    def campaign_summary(
        self,
        facts: list[tuple[str, str]],
        campaign: dict[str, Any],
        status: str,
        detail: str,
    ) -> None:
        """Print the outcome and append the row table built from the journal."""
        self._print(f"[{self._stamp()}] {self.title}: {status}")
        if detail:
            self._print(f"  {detail}")
        path = os.environ.get("GITHUB_STEP_SUMMARY")
        if not path:
            return
        results = {
            str(result.get("row_id")): result
            for result in campaign.get("row_results", [])
        }
        failure = campaign.get("failure") or {}
        lines = [f"### {self.title}: {status}", ""]
        lines += [f"- **{name}:** `{value}`" for name, value in facts]
        if detail:
            lines += ["", f"> {detail}"]
        lines += [
            "",
            "| # | Row | Result | Duration | Phases | Run |",
            "|---|---|---|---|---|---|",
        ]
        for index, row_id in enumerate(campaign.get("planned_rows", []), 1):
            result = results.get(row_id)
            if result is None:
                stopped_here = failure.get("row_id") == row_id
                outcome = (
                    f"stopped in {failure.get('phase')}" if stopped_here else "not run"
                )
                lines.append(f"| {index} | `{row_id}` | {outcome} | | | |")
                continue
            if result.get("status") == "passed":
                outcome = "passed"
            else:
                outcome = f"failed in {result.get('phase')}: {result.get('reason')}"
            phases = ", ".join(
                f"{name} {duration(float(spent))}"
                for name, spent in result.get("phases", [])
            )
            run_id = result.get("run_id")
            lines.append(
                f"| {index} | `{row_id}` | {_cell(outcome)} | "
                f"{_elapsed(result.get('started_at'), result.get('finished_at'))} | "
                f"{phases} | {f'`{run_id}`' if run_id else ''} |"
            )
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n\n")

    def _summary(self, status: str, detail: str) -> None:
        path = os.environ.get("GITHUB_STEP_SUMMARY")
        if not path:
            return
        lines = [f"### {self.title}: {status}", ""]
        lines += [f"- **{name}:** `{value}`" for name, value in self.facts]
        lines.append(f"- **Elapsed:** {duration(self.clock() - self.started)}")
        if detail:
            lines += ["", f"> {detail}"]
        lines += [
            "",
            "| # | Row | Result | Duration | Phases | Run |",
            "|---|---|---|---|---|---|",
        ]
        for index, row_id in enumerate(self.rows or tuple(self.reports), 1):
            report = self.reports.get(row_id)
            if report is None:
                lines.append(f"| {index} | `{row_id}` | not reached | | | |")
                continue
            end = report.finished if report.finished is not None else self.clock()
            phases = ", ".join(
                f"{name} {duration(spent)}" for name, spent in report.phases
            )
            lines.append(
                f"| {index} | `{row_id}` | {report.result} | "
                f"{duration(end - report.started)} | {phases} | "
                f"{f'`{report.run_id}`' if report.run_id else ''} |"
            )
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n\n")
