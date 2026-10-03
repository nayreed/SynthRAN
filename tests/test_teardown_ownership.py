"""Teardown releases only what the accepted run acquired and fences one endpoint."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from synthran.testbed.teardown import controller, state


def _context(tmp_path: Path) -> dict:
    run = tmp_path / "results" / "run-1"
    run.mkdir(parents=True)
    result = run / "teardown-result.json"
    result.write_text(
        json.dumps(
            {
                "schema": state.TEARDOWN_SCHEMA,
                "status": "stopping",
                "run_id": "run-1",
                "configuration_hash": "sha256:configuration",
                "deployment_hash": "sha256:deployment",
                "phases": {},
            }
        ),
        encoding="utf-8",
    )
    return {
        "run_id": "run-1",
        "result_dir": str(run),
        "result_file": str(result),
        "private_execution_dir": str(tmp_path / "private"),
        "deployment_hash": "sha256:deployment",
        "configuration_hash": "sha256:configuration",
        "retry": False,
    }


def _phases(context: dict) -> dict:
    return json.loads(Path(context["result_file"]).read_text(encoding="utf-8"))[
        "phases"
    ]


def _refuse(*args, **kwargs):
    raise AssertionError("an operator-kept reservation must not be released")


def test_kept_reservations_are_recorded_and_never_released(tmp_path, monkeypatch):
    context = _context(tmp_path)
    monkeypatch.setattr(controller, "release_pos_calendar", _refuse)
    monkeypatch.setattr(controller, "release_r2lab_lease", _refuse)
    assert controller._release_pos(context, keep_reservations=True) == 0
    assert controller._release_r2lab(context, keep_reservations=True) == 0
    phases = _phases(context)
    for phase in ("pos_calendar", "r2lab"):
        assert phases[phase]["status"] == "preserved"
        assert phases[phase]["detail"] == "operator requested --keep-reservations"


def test_release_reads_only_the_accepted_run_authority(tmp_path, monkeypatch):
    context = _context(tmp_path)
    calls = []

    def release_pos(authority):
        calls.append(("pos", Path(authority)))
        return {"status": "released"}

    def release_r2lab(result_dir, private_dir):
        calls.append(("r2lab", Path(result_dir), Path(private_dir)))
        return {"status": "skipped"}

    monkeypatch.setattr(controller, "release_pos_calendar", release_pos)
    monkeypatch.setattr(controller, "release_r2lab_lease", release_r2lab)
    assert controller._release_pos(context, keep_reservations=False) == 0
    assert controller._release_r2lab(context, keep_reservations=False) == 0
    run = Path(context["result_dir"])
    assert calls == [
        ("pos", run / "reservation-authority.json"),
        ("r2lab", run, Path(context["private_execution_dir"])),
    ]
    assert _phases(context)["r2lab"]["status"] == "skipped"
    # A retained success is never released again.
    monkeypatch.setattr(controller, "release_pos_calendar", _refuse)
    assert controller._release_pos(context, keep_reservations=False) == 0


@pytest.mark.parametrize(
    "endpoint",
    [
        {"status": "stopping", "deployment_hash": "sha256:deployment"},
        {"status": "accepted-testbed", "deployment_hash": "sha256:other"},
    ],
    ids=["already-fenced", "another-deployment"],
)
def test_fence_refuses_an_endpoint_that_changed(tmp_path, monkeypatch, endpoint):
    context = _context(tmp_path)
    path = tmp_path / "active-deployment.json"
    path.write_text(json.dumps(endpoint), encoding="utf-8")
    before = path.read_bytes()
    monkeypatch.setattr(state, "resolve_teardown_context", lambda _: dict(context))
    with pytest.raises(state.TeardownError, match="changed before teardown fencing"):
        state.begin_teardown(path)
    assert path.read_bytes() == before


def test_fence_marks_only_the_resolved_endpoint_stopping(tmp_path, monkeypatch):
    context = _context(tmp_path)
    path = tmp_path / "active-deployment.json"
    path.write_text(
        json.dumps(
            {"status": "accepted-testbed", "deployment_hash": "sha256:deployment"}
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr(state, "resolve_teardown_context", lambda _: dict(context))
    fenced = state.begin_teardown(path)
    endpoint = json.loads(path.read_text(encoding="utf-8"))
    assert endpoint["status"] == "stopping"
    assert endpoint["teardown_result_file"] == fenced["result_file"]


def test_teardown_without_an_endpoint_changes_nothing(tmp_path):
    with pytest.raises(state.TeardownError):
        state.begin_teardown(tmp_path / "active-deployment.json")
    assert list(tmp_path.iterdir()) == []
