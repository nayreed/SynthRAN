"""Software campaign inputs must fail closed before infrastructure mutation."""

import copy
import datetime as dt
import json
import subprocess
from unittest.mock import patch

import pytest
import yaml

from synthran.qualification.policy import software as live_policy
from synthran.testbed import scenario
from synthran.qualification.campaign import software as software_campaign


def test_all_live_fixtures_resolve_through_production(tmp_path):
    rows = live_policy.software_rows("qualification")
    assert len(rows) == 9
    for row in rows:
        document = live_policy.live_scenario(row, 37)
        path = tmp_path / (row["id"] + ".yml")
        path.write_text(yaml.safe_dump(document))
        deployment = scenario.load_scenario(path, deployment_only=True)["deployment"]
        assert deployment["reservation"]["mode"] == "require-existing"
        assert deployment["reservation"]["host_preparation"] == "bootstrap"
        assert deployment["reservation"]["duration_minutes"] == 37
        assert deployment["r2lab_reservation"]["mode"] == "disabled"
        assert deployment["provider"]["mode"] == "disabled"
        assert deployment["nodes"] == {
            "core": "sopnode-f2",
            "ran": "sopnode-f3",
            "broker": "sopnode-f2",
        }


@pytest.mark.parametrize(
    "mode,row",
    [
        ("qualification", "oai-oai-rfsim"),
        ("debug", ""),
        ("debug", "oai-oai-r2lab-n320"),
        ("anything", ""),
    ],
)
def test_invalid_selection_is_rejected(mode, row):
    with pytest.raises(ValueError):
        live_policy.software_rows(mode, row)


@pytest.mark.parametrize("minutes", [0, -1, True, 1.5, "30"])
def test_explicit_positive_coverage_required(minutes):
    with pytest.raises(ValueError):
        live_policy.coverage_minutes(minutes)


def test_row_cannot_override_canonical_implementation():
    row = copy.deepcopy(live_policy.software_rows("qualification")[0])
    row["core"] = "free5gc"
    with pytest.raises(ValueError):
        live_policy.live_scenario(row, 10)


def test_coverage_reuses_production_read_only_calendar_owner(monkeypatch):
    monkeypatch.setenv("USER", "operator")
    now = dt.datetime.now(dt.timezone.utc)
    event = {
        "id": "owned",
        "owner": "operator",
        "nodes": ["sopnode-f2", "sopnode-f3"],
        "start_date": (now - dt.timedelta(hours=1)).isoformat(),
        "end_date": (now + dt.timedelta(hours=1)).isoformat(),
    }
    commands = []

    def run(argv, **kwargs):
        commands.append(argv)
        assert argv == ["pos", "calendar", "list", "--json"]
        from subprocess import CompletedProcess

        return CompletedProcess(argv, 0, json.dumps([event]), "")

    document = live_policy.live_scenario(
        live_policy.software_rows("qualification")[0], 10
    )
    with patch("synthran.testbed.reservation.pos.run", side_effect=run):
        authority = live_policy.check_coverage(document)
        assert authority["status"] == "required-existing"
        live_policy.check_coverage(document, authority)
        with pytest.raises(ValueError, match="identity changed.*owner 'other'"):
            live_policy.check_coverage(document, {**authority, "owner": "other"})
        # The operator moving the event keeps the same reservation authority.
        event.update(
            id="moved",
            start_date=(now - dt.timedelta(minutes=5)).isoformat(),
            end_date=(now + dt.timedelta(hours=3)).isoformat(),
        )
        moved = live_policy.check_coverage(document, authority)
        assert moved["id"] == "moved" and moved["end"] != authority["end"]
        assert live_policy.same_reservation(authority, moved)
        assert [
            change.split()[0]
            for change in live_policy.reservation_moves(authority, moved)
        ] == [
            "id",
            "start",
            "end",
        ]
        event["owner"] = "somebody-else"
        with pytest.raises(live_policy.reservation.ReservationError):
            live_policy.check_coverage(document)
    assert len(commands) == 5


@pytest.mark.parametrize(
    "status",
    [
        "running",
        "failed",
        "accepted-testbed",
        "stopping",
        "cleanup-failed",
        "invalidated",
    ],
)
def test_unresolved_journal_blocks_even_without_endpoint(tmp_path, status):
    live_policy.write_record(tmp_path / "active.json", {"status": status})
    with pytest.raises(ValueError, match="unreconciled"):
        with live_policy.campaign_lock(tmp_path):
            pytest.fail("must not enter live boundary")


def test_retained_failure_cannot_be_bypassed_by_deleting_active_marker(tmp_path):
    live_policy.write_record(
        tmp_path / "campaigns/one/campaign.json",
        {"schema": live_policy.CAMPAIGN_SCHEMA, "status": "failed"},
    )
    with pytest.raises(ValueError, match="unfinished"):
        live_policy.assert_idle(tmp_path)


@pytest.mark.parametrize("campaign", ["software", "physical"])
@pytest.mark.parametrize(
    "live", [".", "live", ".."], ids=["same", "inside-source", "contains-source"]
)
def test_live_workspace_never_overlaps_the_source_checkout(tmp_path, campaign, live):
    import importlib

    from synthran.qualification.campaign import base

    module = importlib.import_module(f"synthran.qualification.campaign.{campaign}")
    kind = getattr(module, campaign.upper())
    source = tmp_path / "work" / "target"
    source.mkdir(parents=True)
    with pytest.raises(kind.error, match="cannot overlap"):
        base.require_separate_workspace(source, (source / live).resolve(), kind)
    base.require_separate_workspace(source, tmp_path / "home/.synthran/live", kind)


def test_unresolved_journal_and_evidence_survive_a_refused_campaign(tmp_path):
    live_policy.write_record(tmp_path / "active.json", {"status": "failed"})
    live_policy.write_record(
        tmp_path / "campaigns/one/campaign.json",
        {"schema": live_policy.CAMPAIGN_SCHEMA, "status": "failed"},
    )
    before = {
        path.relative_to(tmp_path): path.read_bytes()
        for path in tmp_path.rglob("*")
        if path.is_file()
    }
    with pytest.raises(ValueError, match="unreconciled"):
        with live_policy.campaign_lock(tmp_path):
            pytest.fail("must not enter live boundary")
    after = {
        path.relative_to(tmp_path): path.read_bytes()
        for path in tmp_path.rglob("*")
        if path.is_file() and path.name != "campaign.lock"
    }
    assert after == before


def test_lock_rejects_overlap_and_keeps_state(tmp_path):
    with live_policy.campaign_lock(tmp_path):
        with pytest.raises(ValueError, match="holds"):
            with live_policy.campaign_lock(tmp_path):
                pytest.fail("second campaign acquired lock")
    assert (tmp_path / "campaign.lock").exists()


def test_unknown_state_and_symlinks_fail_closed(tmp_path):
    (tmp_path / ".synthran").mkdir()
    with pytest.raises(ValueError, match="unrecognized"):
        live_policy.assert_idle(tmp_path)
    link = tmp_path / "elsewhere"
    link.symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError, match="symlink"):
        live_policy.assert_idle(link)


def test_exact_source_rejects_wrong_sha_and_dirty_tree(tmp_path):
    from subprocess import run

    run(["git", "init", str(tmp_path)], check=True, capture_output=True)
    run(
        [
            "git",
            "-C",
            str(tmp_path),
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "commit",
            "--allow-empty",
            "-m",
            "base",
        ],
        check=True,
        capture_output=True,
    )
    sha = run(
        ["git", "-C", str(tmp_path), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()
    live_policy.assert_source(tmp_path, sha)
    with pytest.raises(ValueError):
        live_policy.assert_source(tmp_path, "0" * 40)
    (tmp_path / "untracked").touch()
    with pytest.raises(ValueError):
        live_policy.assert_source(tmp_path, sha)


def _software_reservation():
    now = dt.datetime.now(dt.timezone.utc)
    return {
        "status": "required-existing",
        "id": "operator-owned",
        "owner": "operator",
        "nodes": ["sopnode-f2", "sopnode-f3"],
        "start": (now - dt.timedelta(minutes=10)).isoformat(),
        "end": (now + dt.timedelta(hours=8)).isoformat(),
    }


def _patch_software_campaign_runtime(monkeypatch, *, deploy_status=0):
    calls = {
        "coverage": [],
        "deploy": [],
        "teardown": [],
        "validate": [],
        "recovery": [],
    }
    reservation = _software_reservation()

    monkeypatch.setattr(software_campaign, "assert_source", lambda *args: None)

    def clone_source(_source, _target_sha, destination):
        destination.mkdir(parents=True)

    monkeypatch.setattr(software_campaign, "_clone_source", clone_source)

    def check_coverage(document, previous=None):
        calls["coverage"].append(previous)
        return copy.deepcopy(reservation)

    monkeypatch.setattr(software_campaign, "check_coverage", check_coverage)

    def deploy(source, scenario_path):
        # deploy.sh invalidates the previous endpoint before it starts.
        (source / ".synthran/active-deployment.json").unlink(missing_ok=True)
        index = len(calls["deploy"])
        run = source / "results" / f"run-{index}"
        run.mkdir(parents=True)
        calls["deploy"].append((scenario_path, run))
        return deploy_status if index == 0 else 0, run

    monkeypatch.setattr(software_campaign, "_invoke_deploy", deploy)

    def teardown(source):
        calls["teardown"].append(source)
        live_policy.write_record(
            source / ".synthran/active-deployment.json",
            {"status": "torn-down"},
        )
        return 0

    monkeypatch.setattr(software_campaign, "_invoke_teardown", teardown)

    def restore_fresh_nodes(source, document, minimum, evidence_dir, owner):
        calls["recovery"].append((evidence_dir.name, minimum, owner))
        return ["sopnode-f2", "sopnode-f3"]

    monkeypatch.setattr(software_campaign, "restore_fresh_nodes", restore_fresh_nodes)

    def validate_row(run, row_id, target_sha, *, require_teardown=True):
        calls["validate"].append((run.name, row_id, target_sha, require_teardown))
        return {
            "row_id": row_id,
            "run_id": run.name,
            "target_source_sha": target_sha,
            "deployment_hash": "sha256:" + run.name,
            "status": (
                "validated-and-torn-down" if require_teardown else "validated-accepted"
            ),
        }

    monkeypatch.setattr(software_campaign, "validate_row", validate_row)
    monkeypatch.setattr(
        software_campaign,
        "validate_campaign",
        lambda root: {
            "schema": "synthran/software-validation/v1",
            "target_source_sha": "a" * 40,
            "status": "software-qualified",
            "rows": [
                {"row_id": row["id"]}
                for row in live_policy.software_rows("qualification")
            ],
        },
    )
    return calls


def test_software_campaign_runs_nine_rows_in_order_and_clears_active_marker(
    tmp_path, monkeypatch
):
    source = tmp_path / "checkout"
    source.mkdir()
    live_root = tmp_path / "live"
    calls = _patch_software_campaign_runtime(monkeypatch)

    result = software_campaign.run_campaign(
        source=source,
        live_root=live_root,
        target_sha="a" * 40,
        mode="qualification",
        row_id="",
        minimum_remaining_minutes=30,
        workflow_control_sha="b" * 40,
        hosted_ci_run_url="https://github.com/nayreed/SynthRAN/actions/runs/1",
    )

    expected = [row["id"] for row in live_policy.software_rows("qualification")]
    assert result["status"] == "software-qualified"
    assert len(calls["deploy"]) == len(calls["teardown"]) == 9
    assert len(calls["coverage"]) == 10
    assert calls["coverage"][0] is None
    assert all(value is not None for value in calls["coverage"][1:])
    assert not (live_root / "active.json").exists()

    campaigns = list((live_root / "campaigns").iterdir())
    assert len(campaigns) == 1
    campaign = live_policy.read_record(campaigns[0] / "campaign.json")
    assert campaign["status"] == "completed"
    assert [row["row_id"] for row in campaign["rows"]] == expected
    assert campaign["target_source_sha"] == "a" * 40


_CAMPAIGN = {
    "target_sha": "a" * 40,
    "mode": "qualification",
    "row_id": "",
    "minimum_remaining_minutes": 40,
    "workflow_control_sha": "b" * 40,
    "hosted_ci_run_url": "https://github.com/nayreed/SynthRAN/actions/runs/1",
}


def _only_campaign(live_root):
    (campaign_dir,) = (live_root / "campaigns").iterdir()
    return campaign_dir, live_policy.read_record(campaign_dir / "campaign.json")


def test_failed_row_is_cleaned_and_every_later_row_still_runs(tmp_path, monkeypatch):
    source = tmp_path / "checkout"
    source.mkdir()
    live_root = tmp_path / "live"
    calls = _patch_software_campaign_runtime(monkeypatch, deploy_status=17)

    with pytest.raises(
        software_campaign.SoftwareCampaignError,
        match="1 of 9 rows failed: oai-oai-rfsim",
    ):
        software_campaign.run_campaign(source=source, live_root=live_root, **_CAMPAIGN)

    expected = [row["id"] for row in live_policy.software_rows("qualification")]
    assert len(calls["deploy"]) == 9
    assert len(calls["teardown"]) == 8
    assert calls["recovery"] == [("oai-oai-rfsim", 40, "operator")]
    campaign_dir, campaign = _only_campaign(live_root)
    assert campaign["status"] == "rows-failed"
    results = campaign["row_results"]
    assert [result["row_id"] for result in results] == expected
    assert [result["status"] for result in results] == ["failed"] + ["passed"] * 8
    assert results[0]["phase"] == "deployment"
    assert results[0]["recovery"] == "fresh-reimage"
    assert "status 17" in results[0]["reason"]
    assert [row["row_id"] for row in campaign["rows"]] == expected[1:]
    assert (campaign_dir / "failed-rows/run-0").is_dir()
    # Every row ran and the testbed is clean, so a new campaign may start.
    assert not (live_root / "active.json").exists()
    live_policy.assert_idle(live_root)


def test_failed_last_row_leaves_an_idle_workspace_after_reimage(tmp_path, monkeypatch):
    source = tmp_path / "checkout"
    source.mkdir()
    live_root = tmp_path / "live"
    calls = _patch_software_campaign_runtime(monkeypatch)
    deploy = software_campaign._invoke_deploy

    def fail_last(source_dir, scenario_path):
        status, run = deploy(source_dir, scenario_path)
        return (2 if len(calls["deploy"]) == 9 else status), run

    monkeypatch.setattr(software_campaign, "_invoke_deploy", fail_last)

    with pytest.raises(
        software_campaign.SoftwareCampaignError,
        match="1 of 9 rows failed: free5gc-ueransim-rfsim",
    ):
        software_campaign.run_campaign(source=source, live_root=live_root, **_CAMPAIGN)

    campaign_dir, campaign = _only_campaign(live_root)
    assert campaign["status"] == "rows-failed"
    assert not (campaign_dir / "source/.synthran/active-deployment.json").exists()
    live_policy.assert_idle(live_root)


def test_campaign_stops_when_the_reimage_fails(tmp_path, monkeypatch):
    source = tmp_path / "checkout"
    source.mkdir()
    live_root = tmp_path / "live"
    calls = _patch_software_campaign_runtime(monkeypatch, deploy_status=17)

    def broken_restore(*_args):
        raise software_campaign.SoftwareCampaignError("POS re-image failed")

    monkeypatch.setattr(software_campaign, "restore_fresh_nodes", broken_restore)

    with pytest.raises(
        software_campaign.SoftwareCampaignError,
        match="POS re-image failed",
    ):
        software_campaign.run_campaign(source=source, live_root=live_root, **_CAMPAIGN)

    assert len(calls["deploy"]) == 1
    active = live_policy.read_record(live_root / "active.json")
    assert active["status"] == "failed"
    assert active["failure"]["phase"] == "recovery"
    assert active["failure"]["row_id"] == "oai-oai-rfsim"
    # No accepted deployment remains, so the baseline may reconcile it.
    from synthran.qualification import baseline

    _, campaign = _only_campaign(live_root)
    assert (
        baseline._recovery_campaign(live_root, baseline.LAYERS["software"])
        == campaign["campaign_id"]
    )


def test_campaign_stops_when_teardown_leaves_the_deployment_owned(
    tmp_path, monkeypatch
):
    source = tmp_path / "checkout"
    source.mkdir()
    live_root = tmp_path / "live"
    calls = _patch_software_campaign_runtime(monkeypatch)

    def broken_teardown(source_dir):
        calls["teardown"].append(source_dir)
        live_policy.write_record(
            source_dir / ".synthran/active-deployment.json", {"status": "stopping"}
        )
        return 1

    monkeypatch.setattr(software_campaign, "_invoke_teardown", broken_teardown)

    with pytest.raises(
        software_campaign.SoftwareCampaignError,
        match="teardown failed with status 1",
    ):
        software_campaign.run_campaign(source=source, live_root=live_root, **_CAMPAIGN)

    assert len(calls["deploy"]) == 1
    assert calls["recovery"] == []
    active = live_policy.read_record(live_root / "active.json")
    assert active["failure"]["phase"] == "teardown"
    from synthran.qualification import baseline

    with pytest.raises(baseline.SoftwareBaselineError):
        baseline._recovery_campaign(live_root, baseline.LAYERS["software"])


def test_invalid_accepted_evidence_fails_the_row_after_teardown_and_continues(
    tmp_path, monkeypatch
):
    source = tmp_path / "checkout"
    source.mkdir()
    live_root = tmp_path / "live"
    calls = _patch_software_campaign_runtime(monkeypatch)
    validate = software_campaign.validate_row

    def reject_first_accepted(run, row_id, target_sha, *, require_teardown=True):
        if run.name == "run-0" and not require_teardown:
            raise ValueError("UE binding evidence is missing")
        return validate(run, row_id, target_sha, require_teardown=require_teardown)

    monkeypatch.setattr(software_campaign, "validate_row", reject_first_accepted)

    with pytest.raises(software_campaign.SoftwareCampaignError, match="1 of 9"):
        software_campaign.run_campaign(source=source, live_root=live_root, **_CAMPAIGN)

    assert len(calls["deploy"]) == len(calls["teardown"]) == 9
    assert calls["recovery"] == []
    _, campaign = _only_campaign(live_root)
    first = campaign["row_results"][0]
    assert first["status"] == "failed"
    assert first["recovery"] == "torn-down"
    assert "UE binding evidence is missing" in first["reason"]


def test_staged_campaign_runs_each_row_as_its_own_command(
    tmp_path, monkeypatch, capsys
):
    source = tmp_path / "checkout"
    source.mkdir()
    live_root = tmp_path / "live"
    calls = _patch_software_campaign_runtime(monkeypatch, deploy_status=17)
    rows = [row["id"] for row in live_policy.software_rows("qualification")]
    main = software_campaign._main
    common = ["--live-root", str(live_root)]

    assert (
        main(
            [
                "--stage",
                "start",
                "--source",
                str(source),
                *common,
                "--target-sha",
                "a" * 40,
                "--workflow-control-sha",
                "b" * 40,
                "--hosted-ci-run-url",
                "https://github.com/nayreed/SynthRAN/actions/runs/1",
                "--mode",
                "qualification",
                "--minimum-remaining-minutes",
                "40",
            ]
        )
        == 0
    )
    assert calls["deploy"] == []
    # Rows run in the canonical order only.
    assert main(["--stage", "row", *common, "--row-id", rows[1]]) == 1
    assert "out of order" in capsys.readouterr().err
    # The failed first row exits non-zero; the next rows still run and pass.
    assert main(["--stage", "row", *common, "--row-id", rows[0]]) == 1
    for row_id in rows[1:]:
        assert main(["--stage", "row", *common, "--row-id", row_id]) == 0
    capsys.readouterr()
    assert main(["--stage", "finish", *common]) == 1
    assert "1 of 9 rows failed: oai-oai-rfsim" in capsys.readouterr().err
    assert len(calls["deploy"]) == 9


def test_rows_after_a_stop_report_that_they_were_not_run(tmp_path, monkeypatch, capsys):
    source = tmp_path / "checkout"
    source.mkdir()
    live_root = tmp_path / "live"
    calls = _patch_software_campaign_runtime(monkeypatch, deploy_status=17)

    def broken_restore(*_args):
        raise software_campaign.SoftwareCampaignError("POS re-image failed")

    monkeypatch.setattr(software_campaign, "restore_fresh_nodes", broken_restore)
    rows = [row["id"] for row in live_policy.software_rows("qualification")]
    software_campaign.start_campaign(source=source, live_root=live_root, **_CAMPAIGN)
    common = ["--live-root", str(live_root)]

    assert (
        software_campaign._main(["--stage", "row", *common, "--row-id", rows[0]]) == 1
    )
    capsys.readouterr()
    assert (
        software_campaign._main(["--stage", "row", *common, "--row-id", rows[1]]) == 1
    )
    assert (
        f"{rows[1]} was not run: the campaign stopped at {rows[0]}"
        in capsys.readouterr().err
    )
    assert software_campaign._main(["--stage", "finish", *common]) == 1
    assert len(calls["deploy"]) == 1


def test_debug_software_campaign_cannot_emit_qualification_result(
    tmp_path, monkeypatch
):
    source = tmp_path / "checkout"
    source.mkdir()
    calls = _patch_software_campaign_runtime(monkeypatch)
    monkeypatch.setattr(
        software_campaign,
        "validate_campaign",
        lambda _root: pytest.fail("debug run attempted qualification validation"),
    )

    row_id = "open5gs-srsran-rfsim"
    result = software_campaign.run_campaign(
        source=source,
        live_root=tmp_path / "live",
        target_sha="a" * 40,
        mode="debug",
        row_id=row_id,
        minimum_remaining_minutes=15,
        workflow_control_sha="b" * 40,
        hosted_ci_run_url="https://github.com/nayreed/SynthRAN/actions/runs/1",
    )

    assert result["status"] == "debug-validated"
    assert result["row"]["row_id"] == row_id
    assert len(calls["deploy"]) == len(calls["teardown"]) == 1


def test_software_campaign_invokes_only_production_deploy_and_selected_teardown(
    tmp_path, monkeypatch
):
    source = tmp_path / "source"
    source.mkdir()
    scenario_path = source / "scenario.yml"
    scenario_path.write_text("deployment: {}\n")
    observed = []

    def run(argv, **kwargs):
        observed.append((argv, kwargs))
        if argv[:2] == ["bash", "deploy.sh"]:
            (source / "results" / "run-one").mkdir(parents=True)
        return subprocess.CompletedProcess(argv, 0)

    monkeypatch.setattr(software_campaign.subprocess, "run", run)
    status, run_dir = software_campaign._invoke_deploy(source, scenario_path)
    assert status == 0
    assert run_dir == source / "results" / "run-one"
    assert observed[0][0] == [
        "bash",
        "deploy.sh",
        "--config",
        str(scenario_path),
        "--no-input",
    ]
    assert "--no-reservation" not in observed[0][0]

    assert software_campaign._invoke_teardown(source) == 0
    assert observed[1][0] == [
        "bash",
        "teardown.sh",
        "--delete-namespace",
        "--keep-reservations",
    ]


def test_an_interrupted_row_stops_the_campaign_before_any_deploy(
    tmp_path, monkeypatch, capsys
):
    source = tmp_path / "checkout"
    source.mkdir()
    live_root = tmp_path / "live"
    calls = _patch_software_campaign_runtime(monkeypatch)
    rows = [row["id"] for row in live_policy.software_rows("qualification")]
    software_campaign.start_campaign(source=source, live_root=live_root, **_CAMPAIGN)
    active = live_policy.read_record(live_root / "active.json")
    # The first row step was killed after its preflight marked it current.
    live_policy.write_record(
        live_root / "active.json", {**active, "current_row_id": rows[0]}
    )

    with pytest.raises(software_campaign.SoftwareCampaignError, match="interrupted"):
        software_campaign.run_row(live_root=live_root, row_id=rows[0])

    assert calls["deploy"] == []
    stopped = live_policy.read_record(live_root / "active.json")
    assert stopped["status"] == "failed"
    assert stopped["failure"]["phase"] == "interrupted"
    assert stopped["failure"]["row_id"] == rows[0]
    from synthran.qualification import baseline

    # Interrupted before acceptance: no endpoint, so the baseline re-images.
    campaign_dir, campaign = _only_campaign(live_root)
    assert (
        baseline._recovery_campaign(live_root, baseline.LAYERS["software"])
        == campaign["campaign_id"]
    )
    # Interrupted while an accepted deployment is owned: explicit recovery.
    live_policy.write_record(
        campaign_dir / "source/.synthran/active-deployment.json",
        {"status": "accepted"},
    )
    with pytest.raises(baseline.SoftwareBaselineError, match="accepted deployment"):
        baseline._recovery_campaign(live_root, baseline.LAYERS["software"])


def test_reservation_authority_is_owner_and_nodes():
    before = {
        "id": "owned",
        "owner": "operator",
        "nodes": ["sopnode-f2", "sopnode-f3"],
        "start": "2026-10-04T03:00:00+00:00",
        "end": "2026-10-04T05:00:00+00:00",
    }
    moved = dict(
        before,
        id="recreated",
        nodes=["sopnode-f3", "sopnode-f2"],
        start="2026-10-04T04:00:00+00:00",
        end="2026-10-04T07:00:00+00:00",
    )
    assert live_policy.same_reservation(before, moved)
    other_nodes = dict(before, nodes=["sopnode-f2", "sopnode-f4"])
    assert not live_policy.same_reservation(before, other_nodes)
    assert "nodes" in live_policy.reservation_changed_message(before, other_nodes)
