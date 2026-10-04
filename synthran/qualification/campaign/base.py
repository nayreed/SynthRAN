"""Steps the software and physical live campaigns perform in the same order.

docs/architecture/campaign-lifecycle.md compares the two campaigns. The
steps here are the ones with the same call order and the same decisions:
source clone, deploy and teardown invocation, the journals, the retained
row copy, the export and the lifecycle of one deployed row from deploy to
retained torn-down evidence. Each campaign passes its own ``CampaignKind``
(error class, messages, schema and identity fields), and its own clone,
deploy, teardown and validation functions, so the module-level functions
the campaigns expose stay the points that are called.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass
import datetime as dt
from pathlib import Path
import shutil
import subprocess
from typing import Any

from synthran.core.errors import annotate, failure_detail
from synthran.core.timeutil import utc_now_iso
from synthran.qualification.campaign.console import Console
from synthran.qualification.policy.common import read_record, write_record


@dataclass(frozen=True)
class CampaignKind:
    """Error class, messages and journal layout of one campaign."""

    error: type[Exception]
    schema: str
    identity: tuple[str, ...]
    export_files: tuple[str, ...]
    export_directories: tuple[str, ...]
    overlap: str
    collision: str
    not_torn_down: str
    reader_claim: str
    row_exists: str
    deploy_failed: str
    teardown_failed: str
    accepted_invalid: str


@dataclass
class Progress:
    """The phase and row a failure is recorded against.

    ``enter`` also reports the change on the campaign console, when one is
    attached.
    """

    phase: str
    row_id: str | None = None
    console: Console | None = None

    def enter(self, phase: str, row_id: str | None = None) -> None:
        if row_id is not None:
            self.row_id = row_id
        self.phase = phase
        if self.console is not None:
            self.console.enter(phase, self.row_id)

    def note(self, text: str) -> None:
        if self.console is not None:
            self.console.note(text)

    def section(self, title: str) -> AbstractContextManager[None]:
        if self.console is None:
            return nullcontext()
        return self.console.section(title)


def campaign_id(target_sha: str, *qualifiers: str) -> str:
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return "-".join((stamp, target_sha[:12], *qualifiers))


def require_separate_workspace(
    source: Path, live_root: Path, kind: CampaignKind
) -> None:
    if (
        live_root == source
        or live_root in source.parents
        or source in live_root.parents
    ):
        raise kind.error(kind.overlap)


def result_directories(source: Path) -> set[str]:
    root = source / "results"
    if not root.exists():
        return set()
    return {
        path.name for path in root.iterdir() if path.is_dir() and not path.is_symlink()
    }


def clone_source(
    source: Path,
    target_sha: str,
    destination: Path,
    *,
    kind: CampaignKind,
    verify: Callable[[Path, str], None],
) -> None:
    if destination.exists() or destination.is_symlink():
        raise kind.error("campaign source destination already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "git",
            "clone",
            "--no-checkout",
            "--no-hardlinks",
            str(source.resolve()),
            str(destination),
        ],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(destination), "checkout", "--detach", target_sha],
        check=True,
    )
    subprocess.run(
        ["git", "-C", str(destination), "remote", "remove", "origin"],
        check=True,
    )
    verify(destination, target_sha)


def invoke_deploy(
    source: Path,
    scenario: Path,
    *,
    kind: CampaignKind,
    directories: Callable[[Path], set[str]] = result_directories,
) -> tuple[int, Path]:
    before = directories(source)
    completed = subprocess.run(
        ["bash", "deploy.sh", "--config", str(scenario), "--no-input"],
        cwd=source,
        check=False,
    )
    created = directories(source) - before
    if len(created) != 1:
        raise kind.error(
            "production deploy did not create exactly one retained result directory"
        )
    return completed.returncode, source / "results" / created.pop()


def invoke_teardown(source: Path) -> int:
    return subprocess.run(
        ["bash", "teardown.sh", "--delete-namespace", "--keep-reservations"],
        cwd=source,
        check=False,
    ).returncode


def require_previous_torn_down(source: Path, kind: CampaignKind) -> None:
    endpoint = read_record(source / ".synthran/active-deployment.json")
    if endpoint.get("status") != "torn-down":
        raise kind.error(kind.not_torn_down)
    if (source / ".synthran/reader-service-claim.json").exists():
        raise kind.error(kind.reader_claim)


def copy_row_evidence(run: Path, campaign: Path, kind: CampaignKind) -> Path:
    destination = campaign / "rows" / run.name
    if destination.exists() or destination.is_symlink():
        raise kind.error(kind.row_exists)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(run, destination)
    return destination


def _replace_path(path: Path) -> None:
    if path.exists() or path.is_symlink():
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()


def export_campaign(
    campaign: Path,
    destination: Path | None,
    *,
    files: Iterable[str],
    directories: Iterable[str],
) -> None:
    """Replace ``destination`` with the journal, validations, rows and failure row."""
    if destination is None:
        return
    destination = destination.resolve()
    temporary = destination.with_name(destination.name + ".tmp")
    _replace_path(temporary)
    temporary.mkdir(parents=True)
    for name in files:
        source = campaign / name
        if source.is_file():
            shutil.copy2(source, temporary / name)
    for name in directories:
        source = campaign / name
        if source.is_dir():
            shutil.copytree(source, temporary / name)
    current_run = read_record(campaign / "campaign.json").get("current_run_id")
    if isinstance(current_run, str) and current_run:
        failure_run = campaign / "source" / "results" / current_run
        if failure_run.is_dir():
            failure_root = temporary / "failure-row"
            failure_root.mkdir()
            shutil.copytree(failure_run, failure_root / current_run)
    _replace_path(destination)
    temporary.replace(destination)


def active_record(
    campaign: dict[str, Any], kind: CampaignKind, row_id: str | None = None
) -> dict[str, Any]:
    value = {
        "schema": kind.schema,
        "status": "running",
        "campaign_id": campaign["campaign_id"],
        "mode": campaign["mode"],
        **{key: campaign[key] for key in kind.identity},
        "target_source_sha": campaign["target_source_sha"],
        "completed_rows": len(campaign["rows"]),
    }
    if row_id:
        value["current_row_id"] = row_id
    return value


def open_campaign(
    live_root: Path, campaign_dir: Path, campaign: dict[str, Any], kind: CampaignKind
) -> None:
    """Create the campaign directory and its running journals."""
    if campaign_dir.exists() or campaign_dir.is_symlink():
        raise kind.error(kind.collision)
    campaign_dir.mkdir(parents=True)
    write_record(campaign_dir / "campaign.json", campaign)
    write_record(live_root / "active.json", active_record(campaign, kind))


def fail_campaign(
    *,
    root: Path,
    campaign_dir: Path,
    campaign: dict[str, Any],
    phase: str,
    reason: str,
    row_id: str | None,
    export_dir: Path | None,
    kind: CampaignKind,
    error: BaseException | None = None,
) -> None:
    """Journal the failure, fence the workspace with it and export the campaign.

    With ``error``, the failure also carries its ``detail`` record, stamped
    with ``phase`` unless an inner boundary recorded a stage first.
    """
    failure: dict[str, Any] = {"phase": phase, "reason": reason}
    if row_id:
        failure["row_id"] = row_id
    if error is not None:
        failure["detail"] = failure_detail(annotate(error, stage=phase))
    campaign["status"] = "failed"
    campaign["failed_at"] = utc_now_iso()
    campaign["failure"] = failure
    write_record(campaign_dir / "campaign.json", campaign)
    write_record(
        root / "active.json",
        {
            "schema": kind.schema,
            "status": "failed",
            "campaign_id": campaign["campaign_id"],
            **{key: campaign[key] for key in kind.identity},
            "target_source_sha": campaign["target_source_sha"],
            "failure": failure,
        },
    )
    export_campaign(
        campaign_dir,
        export_dir,
        files=kind.export_files,
        directories=kind.export_directories,
    )


def run_deployed_row(
    *,
    progress: Progress,
    kind: CampaignKind,
    live_root: Path,
    campaign_dir: Path,
    campaign: dict[str, Any],
    export_dir: Path | None,
    target_sha: str,
    scenario: Path,
    row_record: Callable[[str, str, str], dict[str, Any]],
    deploy: Callable[[Path, Path], tuple[int, Path]],
    teardown: Callable[[Path], int],
    validate_row: Callable[..., Any],
) -> None:
    """Deploy one prepared row, prove it, tear it down and retain its evidence.

    ``row_record(run_id, deploy_completed_at, status)`` builds the campaign's
    own ``qualification-row.json``. An invalid accepted-testbed record is
    raised only after teardown has run.
    """
    row_id = progress.row_id
    source = campaign_dir / "source"
    progress.enter("deployment")
    deploy_rc, run = deploy(source, scenario)
    progress.note(f"deploy.sh exited with status {deploy_rc}; run {run.name}")
    deploy_completed_at = utc_now_iso()
    campaign["current_run_id"] = run.name
    write_record(campaign_dir / "campaign.json", campaign)
    record = row_record(
        run.name,
        deploy_completed_at,
        "accepted-testbed" if deploy_rc == 0 else "deployment-failed",
    )
    write_record(run / "qualification-row.json", record)
    if deploy_rc != 0:
        raise kind.error(kind.deploy_failed.format(status=deploy_rc))

    progress.enter("accepted-evidence")
    accepted_error: Exception | None = None
    try:
        validate_row(run, row_id, target_sha, require_teardown=False)
    except Exception as error:
        # A zero controller status means accepted-testbed was published.
        # Cleanup still has to run before this evidence failure is raised.
        accepted_error = error

    if accepted_error is not None:
        progress.note(f"accepted-testbed evidence is invalid: {accepted_error}")
    progress.enter("teardown")
    with progress.section(f"teardown.sh output for {row_id}"):
        teardown_rc = teardown(source)
    progress.note(f"teardown.sh exited with status {teardown_rc}")
    record["teardown_completed_at"] = utc_now_iso()
    record["status"] = "torn-down" if teardown_rc == 0 else "cleanup-failed"
    write_record(run / "qualification-row.json", record)
    if teardown_rc != 0:
        raise kind.error(kind.teardown_failed.format(status=teardown_rc))
    if accepted_error is not None:
        raise kind.error(kind.accepted_invalid.format(error=accepted_error))

    progress.enter("torn-down-evidence")
    validate_row(run, row_id, target_sha, require_teardown=True)
    retained = copy_row_evidence(run, campaign_dir, kind)
    validate_row(retained, row_id, target_sha, require_teardown=True)
    campaign["rows"].append({"row_id": row_id, "run_id": run.name})
    campaign.pop("current_run_id", None)
    write_record(campaign_dir / "campaign.json", campaign)
    write_record(live_root / "active.json", active_record(campaign, kind))
    export_campaign(
        campaign_dir,
        export_dir,
        files=kind.export_files,
        directories=kind.export_directories,
    )
    if progress.console is not None:
        progress.console.row_done(run.name)
