"""The stage ledger locates the failed stage and never changes retained evidence."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

from synthran.testbed.support import stages

ROOT = Path(__file__).resolve().parents[1]
NETWORK = ROOT / "deployment/playbooks/network.yml"
RUN_DEPLOYMENT = ROOT / "deployment/scripts/run_deployment.sh"


def _record(phase, status="success", scope=""):
    return {
        "phase": phase,
        "scope": scope,
        "status": status,
        "started_at": "2026-10-02T10:00:00+00:00",
        "completed_at": "2026-10-02T10:01:00+00:00",
    }


def _run(tmp_path, records, *, exit_code=0, accepted=True, failure=None):
    run = tmp_path / "20261002T100000Z-run"
    run.mkdir(parents=True)
    (run / "phase-timings.json").write_text(
        json.dumps({"schema": "synthran/phase-timings/v1", "records": records}),
        encoding="utf-8",
    )
    fingerprint = {"status": "accepted-testbed" if accepted else "failed"}
    if failure:
        fingerprint["failure"] = failure
    (run / "deployment-fingerprint.json").write_text(
        json.dumps(fingerprint), encoding="utf-8"
    )
    (run / "reservation-authority.json").write_text(
        json.dumps({"status": "ready"}), encoding="utf-8"
    )
    if exit_code is not None:
        (run / "controller-exit-code").write_text(f"{exit_code}\n", encoding="utf-8")
    return run


def _statuses(ledger):
    return {entry["stage"]: entry["status"] for entry in ledger["stages"]}


SOFTWARE = [
    _record("reservation", scope="sop"),
    _record("kubernetes_bootstrap"),
    _record("stack_deployment"),
    _record("stack_deployment", scope="transport"),
    _record("stack_deployment", scope="core"),
    _record("stack_deployment", scope="ran"),
    _record("verification"),
]


def test_successful_software_run_names_every_stage_in_order(tmp_path):
    ledger = stages.build(_run(tmp_path, SOFTWARE))
    assert ledger["schema"] == "synthran/deployment-stages/v1"
    assert [entry["stage"] for entry in ledger["stages"]] == list(stages.STAGES)
    assert _statuses(ledger) == {
        "reserve": "succeeded",
        "prepare": "skipped",
        "bootstrap": "succeeded",
        "transport": "succeeded",
        "core": "succeeded",
        "ran": "succeeded",
        "ue": "skipped",
        "acceptance": "succeeded",
        "workload": "skipped",
        "cleanup": "pending",
    }
    assert ledger["outcome"] == {
        "status": "succeeded",
        "exit_code": 0,
        "failed_stage": None,
    }
    by_stage = {entry["stage"]: entry for entry in ledger["stages"]}
    assert [record["scope"] for record in by_stage["core"]["records"]] == ["core"]
    assert by_stage["workload"]["reason"] == (
        "no reader operation was recorded for this deployment"
    )


def test_a_failed_stage_marks_every_later_stage_not_reached(tmp_path):
    records = [
        *SOFTWARE[:4],
        _record("stack_deployment", status="failed", scope="core"),
    ]
    run = _run(
        tmp_path,
        records,
        exit_code=2,
        accepted=False,
        failure={"phase": "provisioning", "exit_code": 2, "reason": "Ansible failed"},
    )
    ledger = stages.build(run)
    assert _statuses(ledger) == {
        "reserve": "succeeded",
        "prepare": "skipped",
        "bootstrap": "succeeded",
        "transport": "succeeded",
        "core": "failed",
        "ran": "not-reached",
        "ue": "skipped",
        "acceptance": "not-reached",
        "workload": "not-reached",
        "cleanup": "pending",
    }
    assert ledger["outcome"]["status"] == "failed"
    assert ledger["outcome"]["failed_stage"] == "core"
    assert ledger["outcome"]["failure"]["phase"] == "provisioning"
    by_stage = {entry["stage"]: entry for entry in ledger["stages"]}
    assert by_stage["ran"]["reason"] == "the run failed before this stage"


def test_runs_without_play_records_share_the_stack_deployment_record(tmp_path):
    records = [
        _record("reservation", scope="sop"),
        _record("kubernetes_bootstrap"),
        _record("stack_deployment", status="incomplete"),
    ]
    ledger = stages.build(_run(tmp_path, records, exit_code=1, accepted=False))
    statuses = _statuses(ledger)
    assert [statuses[stage] for stage in ("transport", "core", "ran")] == ["failed"] * 3
    assert statuses["acceptance"] == "not-reached"
    assert ledger["outcome"]["failed_stage"] == "transport"


def test_physical_rru_and_ue_setup_run_after_bootstrap(tmp_path):
    failed_bootstrap = [
        _record("reservation", scope="sop"),
        _record("reservation", scope="r2lab"),
        _record("kubernetes_bootstrap", status="failed"),
    ]
    ledger = stages.build(
        _run(tmp_path / "bootstrap", failed_bootstrap, exit_code=1, accepted=False)
    )
    statuses = _statuses(ledger)
    assert statuses["bootstrap"] == "failed"
    assert [statuses[stage] for stage in ("ue", "transport", "ran")] == [
        "not-reached"
    ] * 3
    assert ledger["outcome"]["failed_stage"] == "bootstrap"

    failed_transport = [
        *failed_bootstrap[:2],
        _record("kubernetes_bootstrap"),
        _record("r2lab_rru_setup"),
        _record("ue_setup"),
        _record("stack_deployment", status="failed", scope="transport"),
    ]
    ledger = stages.build(
        _run(tmp_path / "transport", failed_transport, exit_code=1, accepted=False)
    )
    statuses = _statuses(ledger)
    assert statuses["prepare"] == "skipped"
    assert statuses["bootstrap"] == statuses["ue"] == "succeeded"
    assert statuses["transport"] == "failed"
    assert statuses["core"] == "not-reached"
    # The RRU record belongs to the RAN stage, which ran before the network plays.
    assert statuses["ran"] == "succeeded"
    assert ledger["outcome"]["failed_stage"] == "transport"


def test_a_running_deployment_leaves_later_stages_pending(tmp_path):
    records = [
        _record("reservation", scope="sop"),
        {**_record("kubernetes_bootstrap"), "status": "running"},
    ]
    ledger = stages.build(_run(tmp_path, records, exit_code=None, accepted=False))
    statuses = _statuses(ledger)
    assert statuses["bootstrap"] == "pending"
    assert statuses["transport"] == "pending"
    assert ledger["outcome"]["status"] == "running"


def test_cleanup_and_workload_outcomes_are_machine_checkable(tmp_path):
    run = _run(tmp_path, SOFTWARE)
    operation = tmp_path / "reader-run"
    operation.mkdir()
    (operation / "operation.json").write_text(
        json.dumps({"operation_id": "op", "status": "complete"}), encoding="utf-8"
    )
    (run / "teardown-result.json").write_text(
        json.dumps({"status": "torn-down"}), encoding="utf-8"
    )
    ledger = stages.build(run, [operation])
    assert _statuses(ledger)["workload"] == "succeeded"
    assert _statuses(ledger)["cleanup"] == "succeeded"
    (run / "teardown-result.json").write_text(
        json.dumps({"status": "failed", "failure": {"phase": "namespace"}}),
        encoding="utf-8",
    )
    (operation / "operation.json").write_text(
        json.dumps({"operation_id": "op", "status": "recovery-required"}),
        encoding="utf-8",
    )
    ledger = stages.build(run, [operation])
    assert _statuses(ledger)["workload"] == "failed"
    assert _statuses(ledger)["cleanup"] == "failed"
    assert ledger["outcome"]["failed_stage"] == "workload"


def test_the_ledger_records_evidence_digests_and_changes_nothing(tmp_path):
    run = _run(tmp_path, SOFTWARE)
    before = {path.name: path.read_bytes() for path in run.iterdir() if path.is_file()}
    ledger = stages.write(run)
    after = {
        path.name: path.read_bytes()
        for path in run.iterdir()
        if path.is_file() and path.name != stages.ARTIFACT
    }
    assert after == before
    assert json.loads((run / stages.ARTIFACT).read_text()) == ledger
    by_stage = {entry["stage"]: entry for entry in ledger["stages"]}
    assert by_stage["acceptance"]["evidence"] == [
        {
            "path": "deployment-fingerprint.json",
            "sha256": "sha256:"
            + hashlib.sha256(before["deployment-fingerprint.json"]).hexdigest(),
        }
    ]


def test_command_writes_and_prints_the_ledger(tmp_path):
    run = _run(tmp_path, SOFTWARE)
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "synthran.testbed.support.stages",
            "--run-dir",
            str(run),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == json.loads(
        (run / stages.ARTIFACT).read_text()
    )
    missing = subprocess.run(
        [
            sys.executable,
            "-m",
            "synthran.testbed.support.stages",
            "--run-dir",
            str(tmp_path / "absent"),
        ],
        capture_output=True,
        text=True,
        cwd=ROOT,
        check=False,
    )
    assert missing.returncode == 1
    assert missing.stderr.strip() == (
        "synthran testbed stages: error: deployment run directory not found: "
        f"{tmp_path / 'absent'}"
    )


@pytest.mark.parametrize("scope", ["transport", "core", "ran"])
def test_each_stack_play_records_its_own_stage(scope):
    plays = yaml.safe_load(NETWORK.read_text(encoding="utf-8"))
    matching = [
        play
        for play in plays
        if any(
            scope in task["ansible.builtin.command"]["argv"]
            for task in play.get("pre_tasks", [])
        )
    ]
    assert len(matching) == 1
    (play,) = matching
    for key, action in (("pre_tasks", "start"), ("post_tasks", "finish")):
        (task,) = play[key]
        argv = task["ansible.builtin.command"]["argv"]
        assert argv[2:] == [
            "synthran",
            "testbed",
            "timing",
            action,
            "--run-dir",
            "{{ run_dir }}",
            "--phase",
            "stack_deployment",
            "--scope",
            scope,
        ]
        assert task["delegate_to"] == "localhost"
        assert task["run_once"] is True
        assert task["become"] is False


def test_deployment_exit_writes_the_ledger_without_changing_the_status():
    text = RUN_DEPLOYMENT.read_text(encoding="utf-8")
    exit_code = text.index('>"$RUN_DIR/controller-exit-code"')
    ledger = text.index("-m synthran testbed stages")
    final_exit = text.index('exit "$status"', ledger)
    assert exit_code < ledger < final_exit
    assert '--run-dir "$RUN_DIR" >/dev/null 2>&1 || true' in text[ledger:final_exit]


def test_teardown_refreshes_the_ledger_and_keeps_its_outcome(tmp_path, capsys):
    from synthran.testbed.teardown import controller

    run = _run(tmp_path, SOFTWARE)
    (run / "teardown-result.json").write_text(
        json.dumps({"status": "torn-down"}), encoding="utf-8"
    )
    controller._refresh_stage_ledger(run)
    ledger = json.loads((run / stages.ARTIFACT).read_text(encoding="utf-8"))
    assert _statuses(ledger)["cleanup"] == "succeeded"

    blocked = tmp_path / "blocked"
    blocked.write_text("", encoding="utf-8")
    controller._refresh_stage_ledger(blocked)
    assert capsys.readouterr().err.startswith("Stage ledger not refreshed: ")


def test_teardown_refreshes_the_ledger_whatever_its_outcome():
    source = (ROOT / "synthran/testbed/teardown/controller.py").read_text(
        encoding="utf-8"
    )
    finally_block = source[source.index("    finally:\n        if context") :]
    assert finally_block.index("_refresh_stage_ledger") < finally_block.index(
        "reader_lock.close()"
    )
