import importlib.util
import io
from pathlib import Path

import pytest

from synthran.qualification.campaign import software as software_campaign
from synthran.qualification.campaign.console import Console, duration
from synthran.qualification.policy import software as live_policy
from tests.test_live_policy import _patch_software_campaign_runtime

ROOT = Path(__file__).resolve().parents[1]


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


def _filter_module():
    path = ROOT / "deployment/scripts/filter_ansible_output.py"
    spec = importlib.util.spec_from_file_location("filter_ansible_output", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_duration_is_compact():
    assert duration(7) == "7s"
    assert duration(125) == "2m 05s"
    assert duration(3725) == "1h 02m 05s"


def test_console_reports_phases_rows_failure_and_summary(tmp_path, monkeypatch):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    output = io.StringIO()
    clock = Clock()
    console = Console(
        "Software campaign c1", ("a", "b", "c"), output=output, clock=clock
    )

    console.begin([("Mode", "qualification")])
    console.enter("source-clone", None)
    clock.now = 5
    console.enter("row-preflight", "a")
    clock.now = 10
    console.enter("deployment", "a")
    with console.section("teardown.sh output for a"):
        console.note("inside")
    clock.now = 70
    console.row_done("run-a")
    clock.now = 75
    console.enter("row-preflight", "b")
    clock.now = 80
    console.enter("deployment", "b")
    clock.now = 200
    console.failed("deployment", "b", "production deployment failed with status 2")

    text = output.getvalue()
    assert "rows (3): a, b, c" in text
    assert "Row 1/3 a > row-preflight  (source-clone took 5s)" in text
    assert "Row 1/3 a > deployment  (row-preflight took 5s)" in text
    assert "::group::teardown.sh output for a\n" in text
    assert "::endgroup::" in text
    assert "Row 1/3 a accepted, torn down and retained in 1m 05s (run run-a)" in text
    assert "Row 2/3 b > row-preflight" in text
    assert (
        "::error title=Software campaign c1::Software campaign c1 failed in "
        "Row 2/3 b, phase deployment: production deployment failed with status 2"
    ) in text

    table = summary.read_text(encoding="utf-8")
    assert table.startswith("### Software campaign c1: failed\n")
    assert "- **Mode:** `qualification`" in table
    assert (
        "| 1 | `a` | torn down | 1m 05s | row-preflight 5s, deployment 1m 00s | `run-a` |"
        in table
    )
    assert "| 2 | `b` | failed in deployment | 2m 05s |" in table
    assert "deployment 2m 00s" in table
    assert "| 3 | `c` | not reached | | | |" in table


def test_console_outside_actions_prints_plain_lines(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    output = io.StringIO()
    console = Console("Physical campaign p1", ("r",), output=output, clock=Clock())
    console.enter("row-preflight", "r")
    with console.section("teardown"):
        pass
    console.failed("row-preflight", "r", "lease missing")
    text = output.getvalue()
    assert "::" not in text
    assert (
        "Physical campaign p1 failed in Row 1/1 r, phase row-preflight: lease missing"
        in text
    )


_RUN = {
    "target_sha": "a" * 40,
    "mode": "qualification",
    "row_id": "",
    "minimum_remaining_minutes": 40,
    "workflow_control_sha": "b" * 40,
    "hosted_ci_run_url": "https://github.com/nayreed/SynthRAN/actions/runs/1",
}


def test_software_campaign_prints_each_row_and_writes_summary(
    tmp_path, monkeypatch, capsys
):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    source = tmp_path / "checkout"
    source.mkdir()
    _patch_software_campaign_runtime(monkeypatch)

    software_campaign.run_campaign(source=source, live_root=tmp_path / "live", **_RUN)

    rows = [row["id"] for row in live_policy.software_rows("qualification")]
    text = capsys.readouterr().out
    for index, row in enumerate(rows, 1):
        for phase in ("row-preflight", "deployment", "teardown", "torn-down-evidence"):
            assert f"Row {index}/9 {row} > {phase}" in text
        assert f"Row {index}/9 {row} accepted, torn down and retained" in text
        assert "::notice title=Software campaign" in text
    assert "] campaign-validation" in text
    assert ": software-qualified" in text
    table = summary.read_text(encoding="utf-8")
    assert table.count("### Software campaign") == 1
    assert ": software-qualified\n" in table
    assert table.count("| passed |") == 9


def test_failed_row_is_annotated_and_the_table_lists_every_row(
    tmp_path, monkeypatch, capsys
):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    source = tmp_path / "checkout"
    source.mkdir()
    _patch_software_campaign_runtime(monkeypatch, deploy_status=17)

    with pytest.raises(software_campaign.SoftwareCampaignError):
        software_campaign.run_campaign(
            source=source, live_root=tmp_path / "live", **_RUN
        )

    first = live_policy.software_rows("qualification")[0]["id"]
    text = capsys.readouterr().out
    assert "deploy.sh exited with status 17" in text
    assert (
        "::error title=Software campaign" in text
        and f"Row 1/9 {first} failed in phase deployment: " in text
        and "(nodes re-imaged; the next row still runs)" in text
    )
    table = summary.read_text(encoding="utf-8")
    assert table.count("### Software campaign") == 1
    assert ": rows-failed\n" in table
    assert (
        f"| 1 | `{first}` | failed in deployment: "
        "production deployment failed with status 17 |"
    ) in table
    assert table.count("| passed |") == 8


def test_stopped_campaign_table_marks_the_rows_that_did_not_run(
    tmp_path, monkeypatch, capsys
):
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    source = tmp_path / "checkout"
    source.mkdir()
    _patch_software_campaign_runtime(monkeypatch, deploy_status=17)

    def broken_restore(*_args):
        raise software_campaign.SoftwareCampaignError("POS re-image failed")

    monkeypatch.setattr(software_campaign, "restore_fresh_nodes", broken_restore)

    with pytest.raises(software_campaign.SoftwareCampaignError, match="re-image"):
        software_campaign.run_campaign(
            source=source, live_root=tmp_path / "live", **_RUN
        )

    first = live_policy.software_rows("qualification")[0]["id"]
    text = capsys.readouterr().out
    assert f"Row 1/9 {first}, phase recovery: POS re-image failed" in text
    table = summary.read_text(encoding="utf-8")
    assert table.count("### Software campaign") == 1
    assert ": stopped\n" in table
    assert f"| 1 | `{first}` | stopped in recovery | | | |" in table
    assert table.count("| not run |") == 8


ANSIBLE = """\
PLAY [Provision nodes] *********************************************************

TASK [k8s/bootstrap : Install packages] ****************************************
ok: [f2]

PLAY [Network] *****************************************************************

TASK [Probe optional route] ****************************************************
fatal: [f3]: FAILED! => {"msg": "optional"}
...ignoring

TASK [Attach core] *************************************************************
fatal: [f2]: FAILED! => {"msg": "core unreachable"}

PLAY RECAP *********************************************************************
f2 : ok=1 changed=0 unreachable=0 failed=1
"""


def test_ansible_filter_groups_plays_and_annotates_failures():
    module = _filter_module()
    output = io.StringIO()
    progress = module.Progress(output, actions=True)
    for line in ANSIBLE.splitlines(keepends=True):
        progress.feed(line)
    progress.finish()
    text = output.getvalue()

    assert text.count("::group::") == 2
    assert text.count("::endgroup::") == 2
    assert text.index("::group::Provision nodes") < text.index("::endgroup::")
    assert text.index("::endgroup::") < text.index("::group::Network")
    assert "IGNORED FAILURE (non-fatal)" in text
    assert text.count("::error ") == 1
    assert "::error title=Network: Attach core::f2 FAILED: core unreachable" in text
    assert text.rindex("::endgroup::") < text.index("Run summary")


def test_ansible_filter_without_actions_keeps_plain_hierarchy():
    module = _filter_module()
    output = io.StringIO()
    progress = module.Progress(output)
    for line in ANSIBLE.splitlines(keepends=True):
        progress.feed(line)
    progress.finish()
    text = output.getvalue()
    assert "::" not in text
    assert "\nProvision nodes\n" in text
    assert "f2: FAILED" in text
