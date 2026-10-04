"""Both live qualification campaigns follow docs/architecture/campaign-lifecycle.md.

The campaigns run their real clone, deploy, teardown, journal and export code
against a fake ``subprocess.run`` that plays git, deploy.sh and teardown.sh.
Only authority inspection and evidence validation are replaced, so every
recorded step, journal and failure outcome comes from the campaign itself.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest

from synthran.core.errors import read_failure
from synthran.core.locks import acquire_exclusive, open_private_lock
from synthran.qualification.campaign import physical as physical_campaign
from synthran.qualification.campaign import software as software_campaign
from synthran.qualification.policy import physical as physical_policy

SHA = "a" * 40
CONTROL_SHA = "b" * 40
SOFTWARE_ROW = "oai-oai-rfsim"
PHYSICAL_ROW = "oai-oai-r2lab-n300"

KINDS = {
    "software": {
        "module": software_campaign,
        "error": software_campaign.SoftwareCampaignError,
        "row": SOFTWARE_ROW,
        "lock": "campaign.lock",
        "validation": {"qualification": "software-validation.json"},
        "debug_validation": "software-validation.json",
        "messages": {
            "previous-row": (
                "the previous row is not terminally torn-down; refusing the next row"
            ),
            "deploy-status": "production deployment failed with status 17",
            "accepted-evidence": (
                "accepted-testbed evidence validation failed: accepted evidence invalid"
            ),
            "teardown-status": "selected production teardown failed with status 3",
            "lock": "another live campaign holds the workspace lock",
            "unreconciled": (
                "unreconciled live campaign: retain state and recover explicitly"
            ),
        },
    },
    "physical": {
        "module": physical_campaign,
        "error": physical_campaign.PhysicalCampaignError,
        "row": PHYSICAL_ROW,
        "lock": "physical.lock",
        "validation": {"qualification": "radio-validation.json"},
        "debug_validation": "debug-validation.json",
        "messages": {
            "previous-row": "the previous physical row is not terminally torn-down",
            "deploy-status": "production physical deployment failed with status 17",
            "accepted-evidence": (
                "accepted-testbed physical evidence validation failed: "
                "accepted evidence invalid"
            ),
            "teardown-status": "selected physical teardown failed with status 3",
            "lock": "another physical campaign holds the workspace lock",
            "unreconciled": "unreconciled physical campaign requires explicit recovery",
        },
    },
}


def _calendar() -> dict:
    return {
        "status": "required-existing",
        "id": "pos-1",
        "owner": "operator",
        "nodes": ["sopnode-f2", "sopnode-f3"],
        "start": "2026-10-02T09:00:00+00:00",
        "end": "2026-10-02T18:00:00+00:00",
    }


def _authority() -> dict:
    return {
        "schema": physical_policy.AUTHORITY_SNAPSHOT_SCHEMA,
        "status": "ready",
        "pos": {key: _calendar()[key] for key in ("id", "owner", "nodes")},
        "r2lab": {"id": 10, "slice_name": "operator"},
        "remote_mutation_performed": False,
    }


def _discovery() -> dict:
    return {
        "schema": physical_policy.RESOURCE_DISCOVERY_SCHEMA,
        "status": "matched",
        "placement": {"core": "sopnode-f2", "ran": "sopnode-f3"},
        "required_resources": ["sopnode-f2", "sopnode-f3"],
        "discovered_resources": ["sopnode-f2", "sopnode-f3"],
        "remote_mutation_performed": False,
    }


class Campaign:
    """One campaign kind wired to recording fakes, with an optional failure."""

    def __init__(self, kind: str, tmp_path: Path, monkeypatch, failure: str = ""):
        self.kind = kind
        self.spec = KINDS[kind]
        self.module = self.spec["module"]
        self.failure = failure
        self.events: list[str] = []
        self.source = tmp_path / "source"
        self.source.mkdir()
        self.live = tmp_path / "live"
        self.export = tmp_path / "export"
        self.runs = 0
        self.deploys = 0
        monkeypatch.setattr(subprocess, "run", self._run)
        monkeypatch.setattr(self.module, "validate_row", self._validate_row)
        if kind == "software":
            monkeypatch.setattr(self.module, "check_coverage", self._coverage)
            monkeypatch.setattr(self.module, "restore_fresh_nodes", self._reimage)
            monkeypatch.setattr(
                self.module, "validate_campaign", self._validate_campaign
            )
        else:
            monkeypatch.setattr(self.module, "discover_resources", self._discover)
            monkeypatch.setattr(self.module, "authority_snapshot", self._authority)
            monkeypatch.setattr(
                self.module, "validate_radio_campaign", self._validate_campaign
            )
            if failure == "rejections":
                monkeypatch.setattr(self.module, "_prove_rejections", self._reject)

    # Fake processes -----------------------------------------------------
    def _run(self, argv, *args, check=False, cwd=None, **kwargs):
        argv = [str(item) for item in argv]
        returncode, stdout = 0, ""
        if argv[:2] == ["git", "clone"]:
            self.events.append("clone")
            if self.failure == "source-clone":
                returncode = 128
            else:
                Path(argv[-1]).mkdir(parents=True)
        elif argv[0] == "git" and argv[3:] == ["rev-parse", "HEAD"]:
            self.events.append("source-check")
            stdout = SHA + "\n"
        elif argv[0] == "git" and argv[3:] == ["status", "--porcelain"]:
            stdout = ""
        elif argv[0] == "git":
            pass
        elif argv[:2] == ["bash", "deploy.sh"]:
            self.deploys += 1
            scenario = Path(argv[argv.index("--config") + 1])
            self.events.append(f"deploy:{scenario.stem}")
            if self.failure != "deploy-no-result":
                self.runs += 1
                run = Path(cwd) / "results" / f"run-{self.runs}"
                run.mkdir(parents=True)
            if self.failure == "deploy-status":
                returncode = 17
        elif argv[:2] == ["bash", "teardown.sh"]:
            self.events.append("teardown")
            status = "torn-down"
            if self.failure == "previous-row":
                status = "accepted-testbed"
            if self.failure in {"teardown-status", "accepted-and-teardown"}:
                returncode = 3
            endpoint = Path(cwd) / ".synthran/active-deployment.json"
            endpoint.parent.mkdir(parents=True, exist_ok=True)
            endpoint.write_text(json.dumps({"status": status}), encoding="utf-8")
        else:
            raise AssertionError(f"unexpected command {argv}")
        if check and returncode:
            raise subprocess.CalledProcessError(returncode, argv)
        return subprocess.CompletedProcess(argv, returncode, stdout, "")

    # Fake authority -----------------------------------------------------
    def _coverage(self, document, previous=None):
        self.events.append("coverage" if previous is None else "coverage-recheck")
        if self.failure == "coverage" and previous is None:
            raise ValueError("live campaign cannot create or bypass a POS reservation")
        if self.failure == "coverage-recheck" and previous is not None:
            raise ValueError(
                "operator reservation identity changed during the campaign"
            )
        if self.failure == "moving" and previous is not None:
            # The operator moves the event before each row: new id and window.
            moved = self.events.count("coverage-recheck")
            return dict(
                _calendar(),
                id=f"pos-{moved + 1}",
                start=f"2026-10-02T{9 + moved:02d}:00:00+00:00",
                end=f"2026-10-02T{18 + moved:02d}:00:00+00:00",
            )
        return _calendar()

    def _reimage(self, source, document, minimum, evidence_dir, owner):
        self.events.append(f"reimage:{evidence_dir.name}")
        return ["sopnode-f2", "sopnode-f3"]

    def _reject(self, **_kwargs):
        self.events.append("rejections")
        raise physical_campaign.PhysicalCampaignError("rejection proof failed")

    def _discover(self):
        self.events.append("discover")
        if self.failure == "discovery":
            raise ValueError("POS resource discovery failed")
        result = _discovery()
        if self.failure == "discovery-drift" and self.events.count("discover") > 1:
            result["discovered_resources"] = ["sopnode-f2"]
        return result

    def _authority(self, document, minimum, directory, previous=None):
        self.events.append("authority" if previous is None else "authority-recheck")
        if self.failure == "authority" and previous is None:
            raise ValueError("R2Lab lease does not cover the POS reservation")
        result = _authority()
        if self.failure == "authority-drift" and previous is not None:
            result["r2lab"] = {"id": 11, "slice_name": "operator"}
        return result

    # Fake evidence validation ------------------------------------------
    def _validate_row(self, run, row_id, target_sha, *, require_teardown=True):
        stage = "torn-down" if require_teardown else "accepted"
        self.events.append(f"validate:{stage}")
        if stage == "accepted" and self.failure in {
            "accepted-evidence",
            "accepted-and-teardown",
        }:
            raise ValueError("accepted evidence invalid")
        if stage == "torn-down" and self.failure == "torn-down-evidence":
            raise ValueError("teardown is incomplete")
        # In debug mode the third torn-down validation is the campaign result.
        if (
            stage == "torn-down"
            and self.failure == "campaign-validation"
            and self.mode == "debug"
            and self.events.count("validate:torn-down") == 3
        ):
            raise ValueError("campaign is not complete")
        return {"row_id": row_id, "run_id": run.name, "status": stage}

    def _validate_campaign(self, campaign_dir):
        self.events.append("validate:campaign")
        if self.failure == "campaign-validation":
            raise ValueError("campaign is not complete")
        return {"status": "qualified", "rows": []}

    # Running ------------------------------------------------------------
    def run(self, mode: str = "debug") -> dict:
        self.mode = mode
        arguments = {
            "source": self.source,
            "live_root": self.live,
            "target_sha": SHA,
            "mode": mode,
            "row_id": self.spec["row"] if mode == "debug" else "",
            "minimum_remaining_minutes": 30,
            "workflow_control_sha": CONTROL_SHA,
            "hosted_ci_run_url": "https://ci.example/run/1",
            "export_dir": self.export,
        }
        if self.kind == "physical":
            arguments["radio_unit"] = "n300"
        return self.module.run_campaign(**arguments)

    def campaign_dir(self) -> Path:
        (directory,) = (self.live / "campaigns").iterdir()
        return directory

    def source_root(self) -> Path:
        return self.campaign_dir() / "source"

    def journal(self) -> dict:
        return json.loads((self.campaign_dir() / "campaign.json").read_text())

    def active(self) -> dict:
        return json.loads((self.live / "active.json").read_text())


def _shared(events: list[str]) -> list[str]:
    """Steps both campaigns perform, with authority inspection left out."""

    specific = {
        "coverage",
        "coverage-recheck",
        "rejections",
        "discover",
        "authority",
        "authority-recheck",
    }
    return [
        "deploy" if event.startswith("deploy:") else event
        for event in events
        if event not in specific
    ]


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_qualification_campaign_runs_every_row_in_the_documented_order(
    kind, tmp_path, monkeypatch
):
    campaign = Campaign(kind, tmp_path, monkeypatch)
    result = campaign.run("qualification")

    rows = [
        row["id"]
        for row in (
            software_campaign.software_rows("qualification")
            if kind == "software"
            else physical_policy.physical_rows("n300", "qualification")
        )
    ]
    per_row = [
        "source-check",
        "deploy",
        "validate:accepted",
        "teardown",
        "validate:torn-down",
        "validate:torn-down",
    ]
    assert _shared(campaign.events) == [
        "source-check",
        "clone",
        "source-check",
        *per_row * len(rows),
        "validate:campaign",
    ]
    if kind == "software":
        assert campaign.events[:2] == ["source-check", "coverage"]
        assert campaign.events.count("coverage-recheck") == len(rows)
    else:
        assert campaign.events[1:3] == ["discover", "authority"]
        assert campaign.events.count("authority-recheck") == len(rows)
        assert campaign.events.count("discover") == len(rows) + 1
    assert [
        event[7:] for event in campaign.events if event.startswith("deploy:")
    ] == rows

    journal = campaign.journal()
    assert journal["status"] == "completed"
    assert [row["row_id"] for row in journal["rows"]] == rows
    assert "current_run_id" not in journal and "failure" not in journal
    assert not (campaign.live / "active.json").exists()
    for row in journal["rows"]:
        record = json.loads(
            (
                campaign.campaign_dir()
                / "rows"
                / row["run_id"]
                / "qualification-row.json"
            ).read_text()
        )
        assert record["status"] == "torn-down"
        assert record["row_id"] == row["row_id"]
        assert record["deploy_completed_at"] <= record["teardown_completed_at"]
    validation = KINDS[kind]["validation"]["qualification"]
    assert result == json.loads((campaign.campaign_dir() / validation).read_text())
    exported = json.loads((campaign.export / "campaign.json").read_text())
    assert exported == journal
    assert (campaign.export / validation).is_file()
    assert sorted(path.name for path in (campaign.export / "rows").iterdir()) == sorted(
        row["run_id"] for row in journal["rows"]
    )
    assert not (campaign.export / "failure-row").exists()


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_running_journal_names_the_campaign_and_current_row(
    kind, tmp_path, monkeypatch
):
    campaign = Campaign(kind, tmp_path, monkeypatch)
    seen = []
    deploy = subprocess.run

    def observe(argv, *args, **kwargs):
        if list(argv[:2]) == ["bash", "deploy.sh"]:
            seen.append(json.loads((campaign.live / "active.json").read_text()))
        return deploy(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", observe)
    campaign.run("debug")
    (active,) = seen
    identity = ["radio_unit"] if kind == "physical" else []
    assert set(active) == {
        "schema",
        "status",
        "campaign_id",
        "mode",
        *identity,
        "target_source_sha",
        "completed_rows",
        "current_row_id",
    }
    journal = campaign.journal()
    assert active == {
        "schema": journal["schema"],
        "status": "running",
        "campaign_id": journal["campaign_id"],
        "mode": "debug",
        **({"radio_unit": "n300"} if kind == "physical" else {}),
        "target_source_sha": SHA,
        "completed_rows": 0,
        "current_row_id": KINDS[kind]["row"],
    }


def test_shared_steps_match_between_the_campaigns(tmp_path, monkeypatch):
    traces = {}
    for kind in sorted(KINDS):
        (tmp_path / kind).mkdir()
        campaign = Campaign(kind, tmp_path / kind, monkeypatch)
        campaign.run("debug")
        traces[kind] = _shared(campaign.events)
        validation = campaign.campaign_dir() / KINDS[kind]["debug_validation"]
        assert json.loads(validation.read_text())["status"] == "debug-validated"
    assert traces["software"] == traces["physical"]


# Failure outcomes: phase, reason, row status, teardown and failure-row export.
FAILURES = {
    "source-clone": ("source-clone", None, None, False, False),
    "deploy-status": ("deployment", "deploy-status", "deployment-failed", False, True),
    "deploy-no-result": (
        "deployment",
        "production deploy did not create exactly one retained result directory",
        None,
        False,
        False,
    ),
    "accepted-evidence": ("teardown", "accepted-evidence", "torn-down", True, True),
    "teardown-status": (
        "teardown",
        "teardown-status",
        "cleanup-failed",
        True,
        True,
    ),
    "accepted-and-teardown": (
        "teardown",
        "teardown-status",
        "cleanup-failed",
        True,
        True,
    ),
    "torn-down-evidence": (
        "torn-down-evidence",
        "teardown is incomplete",
        "torn-down",
        True,
        True,
    ),
    "campaign-validation": (
        "campaign-validation",
        "campaign is not complete",
        "torn-down",
        True,
        False,
    ),
}


def _assert_failed(campaign: Campaign, phase: str, reason: str | None, row: bool):
    journal = campaign.journal()
    failure = journal["failure"]
    assert journal["status"] == "failed" and journal["failed_at"]
    assert failure["phase"] == phase
    if reason is not None:
        assert failure["reason"] == reason
    assert (failure.get("row_id") == campaign.spec["row"]) is row
    active = campaign.active()
    identity = ["radio_unit"] if campaign.kind == "physical" else []
    assert set(active) == {
        "schema",
        "status",
        "campaign_id",
        *identity,
        "target_source_sha",
        "failure",
    }
    assert active["schema"] == journal["schema"]
    assert set(failure) == {
        "phase",
        "reason",
        "detail",
        *(["row_id"] if row else []),
    }
    detail = read_failure(failure)
    assert detail == failure["detail"]
    assert detail["schema"] == "synthran/failure-detail/v1"
    assert (detail["stage"], detail["message"]) == (phase, failure["reason"])
    without_detail = {key: value for key, value in failure.items() if key != "detail"}
    assert (
        read_failure(without_detail)["stage"],
        read_failure(without_detail)["message"],
    ) == (
        phase,
        failure["reason"],
    )
    assert active["status"] == "failed"
    assert active["failure"] == failure
    assert active["campaign_id"] == journal["campaign_id"]
    assert ("radio_unit" in active) is (campaign.kind == "physical")
    exported = json.loads((campaign.export / "campaign.json").read_text())
    assert exported == journal


# Software row failures that leave a clean testbed: the row is recorded and the
# campaign goes on. Phase, reason, row status, teardown and recovery.
SOFTWARE_ROW_FAILURES = {
    "deploy-status": (
        "deployment",
        "deploy-status",
        "deployment-failed",
        False,
        "fresh-reimage",
    ),
    "deploy-no-result": (
        "deployment",
        "production deploy did not create exactly one retained result directory",
        None,
        False,
        "fresh-reimage",
    ),
    "accepted-evidence": (
        "teardown",
        "accepted-evidence",
        "torn-down",
        True,
        "torn-down",
    ),
    "torn-down-evidence": (
        "torn-down-evidence",
        "teardown is incomplete",
        "torn-down",
        True,
        "torn-down",
    ),
}


@pytest.mark.parametrize("failure", sorted(SOFTWARE_ROW_FAILURES))
def test_software_row_failure_is_recorded_and_the_campaign_finishes(
    failure, tmp_path, monkeypatch
):
    campaign = Campaign("software", tmp_path, monkeypatch, failure)
    phase, reason, row_status, torn_down, recovery = SOFTWARE_ROW_FAILURES[failure]
    reason = KINDS["software"]["messages"].get(reason, reason)
    with pytest.raises(
        software_campaign.SoftwareCampaignError,
        match=f"1 of 1 rows failed: {SOFTWARE_ROW}",
    ):
        campaign.run("debug")
    journal = campaign.journal()
    assert journal["status"] == "rows-failed"
    assert "failure" not in journal
    assert "current_run_id" not in journal
    (result,) = journal["row_results"]
    assert (result["row_id"], result["status"]) == (SOFTWARE_ROW, "failed")
    assert (result["phase"], result["reason"]) == (phase, reason)
    assert result["recovery"] == recovery
    assert result["detail"]["stage"] == phase
    assert ("teardown" in campaign.events) is torn_down
    assert (f"reimage:{SOFTWARE_ROW}" in campaign.events) is (
        recovery == "fresh-reimage"
    )
    assert not (campaign.live / "active.json").exists()
    if row_status is None:
        assert result["run_id"] is None
    else:
        run = campaign.source_root() / "results" / result["run_id"]
        record = json.loads((run / "qualification-row.json").read_text())
        assert record["status"] == row_status
        retained = campaign.export / "failed-rows" / result["run_id"]
        assert (retained / "qualification-row.json").is_file()
    exported = json.loads((campaign.export / "campaign.json").read_text())
    assert exported == journal


@pytest.mark.parametrize(
    ("kind", "failure"),
    [
        (kind, failure)
        for kind in sorted(KINDS)
        for failure in sorted(FAILURES)
        if not (kind == "software" and failure in SOFTWARE_ROW_FAILURES)
    ],
)
def test_each_shared_stage_fails_the_same_way(kind, failure, tmp_path, monkeypatch):
    campaign = Campaign(kind, tmp_path, monkeypatch, failure)
    phase, reason, row_status, torn_down, failure_row = FAILURES[failure]
    reason = KINDS[kind]["messages"].get(reason, reason)
    with pytest.raises(KINDS[kind]["error"]) as raised:
        campaign.run("debug")
    if failure == "source-clone":
        assert isinstance(raised.value.__cause__, subprocess.CalledProcessError)
        detail = campaign.journal()["failure"]["detail"]
        assert detail["type"] == "subprocess.CalledProcessError"
        assert detail["raised_in"] == "synthran.qualification.campaign.base"
    else:
        assert str(raised.value) == reason
    clone_failed = failure == "source-clone"
    # The software campaign validates in its own finish step, outside any row.
    campaign_level = kind == "software" and failure == "campaign-validation"
    _assert_failed(
        campaign,
        phase,
        None if clone_failed else reason,
        not (clone_failed or campaign_level),
    )
    assert ("teardown" in campaign.events) is torn_down
    journal = campaign.journal()
    if row_status is None:
        assert "current_run_id" not in journal
    else:
        run_id = journal.get("current_run_id") or journal["rows"][-1]["run_id"]
        run = campaign.source_root() / "results" / run_id
        record = json.loads((run / "qualification-row.json").read_text())
        assert record["status"] == row_status
        assert ("teardown_completed_at" in record) is torn_down
    assert (campaign.export / "failure-row").exists() is failure_row
    if failure_row:
        (retained,) = (campaign.export / "failure-row").iterdir()
        assert retained.name == journal["current_run_id"]


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_qualification_validation_failure_keeps_every_completed_row(
    kind, tmp_path, monkeypatch
):
    campaign = Campaign(kind, tmp_path, monkeypatch, "campaign-validation")
    with pytest.raises(KINDS[kind]["error"], match="campaign is not complete"):
        campaign.run("qualification")
    journal = campaign.journal()
    assert journal["failure"]["phase"] == "campaign-validation"
    if kind == "software":
        assert "row_id" not in journal["failure"]
        assert len(journal["row_results"]) == len(journal["rows"])
    else:
        assert journal["failure"]["row_id"] == journal["rows"][-1]["row_id"]
    assert "current_run_id" not in journal
    assert campaign.events[-1] == "validate:campaign"
    assert not (campaign.export / "failure-row").exists()
    validation = KINDS[kind]["validation"]["qualification"]
    assert not (campaign.campaign_dir() / validation).exists()


def test_a_moved_reservation_is_logged_and_every_row_still_runs(
    tmp_path, monkeypatch, capsys
):
    campaign = Campaign("software", tmp_path, monkeypatch, "moving")
    campaign.run("qualification")
    rows = len(software_campaign.software_rows("qualification"))
    journal = campaign.journal()
    assert journal["status"] == "completed"
    assert journal["reservation"]["id"] == "pos-1"
    assert journal["last_reservation"]["id"] == f"pos-{rows + 1}"
    output = capsys.readouterr().out
    assert output.count("POS reservation moved: id 'pos-") == rows


def test_previous_row_must_be_torn_down_before_the_next(tmp_path, monkeypatch):
    for kind in sorted(KINDS):
        (tmp_path / kind).mkdir()
        campaign = Campaign(kind, tmp_path / kind, monkeypatch, "previous-row")
        with pytest.raises(KINDS[kind]["error"], match="torn-down"):
            campaign.run("qualification")
        journal = campaign.journal()
        assert len(journal["rows"]) == 1
        assert journal["failure"]["phase"] == "row-preflight"
        assert journal["failure"]["reason"] == KINDS[kind]["messages"]["previous-row"]
        assert journal["failure"]["row_id"] != journal["rows"][0]["row_id"]
        assert campaign.events.count("teardown") == 1


@pytest.mark.parametrize(
    ("kind", "failure", "phase", "row"),
    [
        ("software", "coverage-recheck", "row-preflight", True),
        ("physical", "rejections", "unsupported-rejections", False),
        ("physical", "discovery", "resource-discovery", False),
        ("physical", "authority", "dual-authority", False),
        ("physical", "discovery-drift", "row-preflight", True),
        ("physical", "authority-drift", "row-preflight", True),
    ],
)
def test_authority_failures_stop_before_deployment(
    kind, failure, phase, row, tmp_path, monkeypatch
):
    campaign = Campaign(kind, tmp_path, monkeypatch, failure)
    with pytest.raises(KINDS[kind]["error"]):
        campaign.run("debug")
    _assert_failed(campaign, phase, None, row)
    assert campaign.deploys == 0
    assert "teardown" not in campaign.events


def test_software_authority_failure_before_the_journal_leaves_no_state(
    tmp_path, monkeypatch
):
    campaign = Campaign("software", tmp_path, monkeypatch, "coverage")
    with pytest.raises(ValueError, match="cannot create or bypass"):
        campaign.run("debug")
    assert sorted(path.name for path in campaign.live.iterdir()) == ["campaign.lock"]
    assert campaign.events == ["source-check", "coverage"]


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_a_held_workspace_lock_refuses_a_second_campaign(kind, tmp_path, monkeypatch):
    campaign = Campaign(kind, tmp_path, monkeypatch)
    campaign.live.mkdir(mode=0o700)
    with open_private_lock(campaign.live / KINDS[kind]["lock"]) as lock:
        acquire_exclusive(lock)
        with pytest.raises(Exception) as raised:
            campaign.run("debug")
    assert str(raised.value) == KINDS[kind]["messages"]["lock"]
    assert campaign.events == ["source-check"]
    assert not (campaign.live / "campaigns").exists()


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_an_unreconciled_workspace_refuses_a_new_campaign(kind, tmp_path, monkeypatch):
    # A failed teardown stops both campaigns with the deployment still owned.
    failed = Campaign(kind, tmp_path, monkeypatch, "teardown-status")
    with pytest.raises(KINDS[kind]["error"]):
        failed.run("debug")
    before = failed.active()

    (tmp_path / "retry").mkdir()
    retry = Campaign(kind, tmp_path / "retry", monkeypatch)
    retry.live = failed.live
    with pytest.raises(Exception) as raised:
        retry.run("debug")
    assert str(raised.value) == KINDS[kind]["messages"]["unreconciled"]
    assert retry.deploys == 0
    assert failed.active() == before
    assert len(list((failed.live / "campaigns").iterdir())) == 1


@pytest.mark.parametrize("kind", sorted(KINDS))
def test_command_line_reports_refusal_with_status_one(
    kind, tmp_path, monkeypatch, capsys
):
    campaign = Campaign(kind, tmp_path, monkeypatch, "deploy-status")
    argv = [
        "--source",
        str(campaign.source),
        "--live-root",
        str(campaign.live),
        "--target-sha",
        SHA,
        "--workflow-control-sha",
        CONTROL_SHA,
        "--hosted-ci-run-url",
        "https://ci.example/run/1",
        "--mode",
        "debug",
        "--row-id",
        campaign.spec["row"],
        "--minimum-remaining-minutes",
        "30",
    ]
    if kind == "physical":
        argv += ["--radio-unit", "n300"]
    assert campaign.module.main(argv) == 1
    label = "Software" if kind == "software" else "Physical"
    reason = KINDS[kind]["messages"]["deploy-status"]
    if kind == "software":
        # The row is recorded and cleaned up; the campaign then reports it.
        reason = f"1 of 1 rows failed: {SOFTWARE_ROW} in deployment: {reason}"
    assert capsys.readouterr().err == f"{label} qualification refused: {reason}\n"
