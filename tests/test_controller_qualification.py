"""Permanent contracts for manual Duckburg controller qualification."""

from __future__ import annotations

from contextlib import chdir
from pathlib import Path
import tempfile
from unittest.mock import patch

import pytest
import yaml

from synthran.qualification import controller as controller_qualification
from synthran.qualification.policy.software import software_rows
from synthran.testbed import candidates
from synthran.testbed import scenario

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github/workflows/controller-qualification.yml"
SOFTWARE_WORKFLOW = ROOT / ".github/workflows/integration-rfsim.yml"
PHYSICAL_WORKFLOW = ROOT / ".github/workflows/hil-r2lab.yml"
QUALIFICATION_WORKFLOW = ROOT / ".github/workflows/_qualification.yml"
LAUNCHER_LAYERS = {
    WORKFLOW: "controller",
    SOFTWARE_WORKFLOW: "software",
    PHYSICAL_WORKFLOW: "physical",
}
DUCKBURG_LABELS = ["self-hosted", "linux", "x64", "duckburg-controller"]
CANONICAL_REJECTION = "UERANSIM cannot drive an R2Lab physical radio"


def _write_fixture(path: Path, document: dict) -> None:
    path.write_text(yaml.safe_dump(document, sort_keys=False), encoding="utf-8")


def test_controller_policy_uses_canonical_matrix_without_second_support_table():
    policy = controller_qualification.load_policy()
    matrix = candidates.load_matrix()
    assert len(matrix["rows"]) == 27
    assert sum(row["state"] != "unsupported" for row in matrix["rows"]) == 21
    assert sum(row["state"] == "unsupported" for row in matrix["rows"]) == 6

    for forbidden in ("rows", "cores", "rans", "radios", "radio_units"):
        assert forbidden not in policy

    placement = policy["placement"]
    assert placement == {
        "core": "sopnode-f2",
        "ran": "sopnode-f3",
        "broker": "sopnode-f2",
    }
    assert policy["reservation_intent"]["sop"] == {
        "mode": "require-existing",
        "host_preparation": "preserve",
    }
    assert policy["reservation_intent"]["r2lab"]["mode"] == "require-existing"
    assert policy["reservation_intent"]["provider"]["mode"] == "disabled"


def test_controller_fixtures_cover_all_rows_with_deterministic_ue_policy():
    policy = controller_qualification.load_policy()
    matrix = candidates.load_matrix()
    catalog = yaml.safe_load(
        (ROOT / "deployment/group_vars/all/ue_catalog.yaml").read_text(encoding="utf-8")
    )["ues"]

    assert policy["ue_selection"]["rfsim"] == ["uesim01", "uesim02", "uesim03"]
    assert policy["ue_selection"]["r2lab"] == ["qhat01", "qhat20"]
    assert catalog["qhat01"]["mode"] == "mbim"
    assert catalog["qhat20"]["mode"] == "qmi"

    generated = {}
    for row in matrix["rows"]:
        fixture = controller_qualification.fixture_for_row(row, policy)
        deployment = fixture["deployment"]
        generated[row["id"]] = fixture
        assert deployment["nodes"]["core"] == "sopnode-f2"
        assert deployment["nodes"]["ran"] == "sopnode-f3"
        assert deployment["nodes"]["core"] != deployment["nodes"]["ran"]
        assert deployment["provider"]["mode"] == "disabled"
        assert deployment["reservation"]["mode"] == "require-existing"
        assert deployment["reservation"]["host_preparation"] == "preserve"
        if row["platform"] == "rfsim":
            assert deployment["ues"] == policy["ue_selection"]["rfsim"]
            assert deployment["r2lab_reservation"]["mode"] == "disabled"
            assert "ru" not in deployment
        else:
            assert deployment["ues"] == policy["ue_selection"]["r2lab"]
            assert deployment["r2lab_reservation"]["mode"] == "require-existing"
            assert deployment["ru"] == row["radio_unit"]

    assert len(generated) == 27


def test_supported_controller_fixtures_pass_production_scenario_authority():
    policy = controller_qualification.load_policy()
    rows = [
        row for row in candidates.load_matrix()["rows"] if row["state"] != "unsupported"
    ]
    with tempfile.TemporaryDirectory(prefix="synthran-controller-supported-") as tmp:
        root = Path(tmp)
        # Checkout defaults resolve whatever the working directory is.
        with chdir(root):
            for row in rows:
                source = root / f"{row['id']}.yml"
                _write_fixture(
                    source,
                    controller_qualification.fixture_for_row(row, policy),
                )
                resolved = scenario.load_scenario(source, deployment_only=True)
                deployment = resolved["deployment"]
                assert deployment["core"] == row["core"]
                assert deployment["ran"] == row["ran"]
                assert deployment["platform"] == row["platform"]
                assert deployment["bridge_enabled"] is True


def test_physical_ueransim_rejects_before_reservation_normalization():
    policy = controller_qualification.load_policy()
    rows = [
        row for row in candidates.load_matrix()["rows"] if row["state"] == "unsupported"
    ]
    assert len(rows) == 6

    with tempfile.TemporaryDirectory(prefix="synthran-controller-reject-") as tmp:
        root = Path(tmp)
        # Checkout defaults resolve whatever the working directory is.
        with chdir(root):
            for row in rows:
                source = root / f"{row['id']}.yml"
                _write_fixture(
                    source,
                    controller_qualification.fixture_for_row(row, policy),
                )
                with patch(
                    "synthran.testbed.scenario._normalize_reservation_policy",
                    side_effect=AssertionError(
                        "reservation normalization must not be reached"
                    ),
                ):
                    with pytest.raises(ValueError, match=CANONICAL_REJECTION):
                        scenario.load_scenario(source, deployment_only=True)


@pytest.mark.parametrize(
    "command",
    [
        ["python3.11", "--version"],
        ["git", "--version"],
        ["git", "rev-parse", "HEAD"],
        ["ssh", "-V"],
        ["ansible", "--version"],
        ["ansible-playbook", "--version"],
        ["helm", "version", "--short"],
        ["kubectl", "version", "--client=true", "--output=json"],
    ],
)
def test_controller_read_only_probe_allowlist_accepts_only_reviewed_commands(command):
    controller_qualification.assert_read_only_command(command)


@pytest.mark.parametrize(
    "command",
    [
        ["git", "clean", "-ffdx"],
        ["helm", "install", "core", "chart"],
        ["helm", "upgrade", "core", "chart"],
        ["helm", "uninstall", "core"],
        ["kubectl", "apply", "-f", "object.yml"],
        ["kubectl", "delete", "namespace", "open5gs"],
        ["kubectl", "rollout", "restart", "deployment/core"],
        ["ansible-playbook", "deployment/playbooks/site.yml"],
        ["ansible-playbook", "deployment/playbooks/network.yml"],
        ["pos", "allocations", "free"],
        ["pos", "nodes", "load"],
        ["rhubarbe", "load", "1"],
        ["rhubarbe", "on", "1"],
        ["rhubarbe", "bye"],
        ["deploy.sh"],
        ["teardown.sh"],
        ["deployment/scripts/reserve_sop.py"],
        ["deployment/scripts/reserve_r2lab.py"],
        ["deployment/scripts/run_deployment.sh"],
    ],
)
def test_controller_probe_allowlist_rejects_mutation_commands(command):
    with pytest.raises(ValueError, match="not read-only allowlisted"):
        controller_qualification.assert_read_only_command(command)


def _workflow(path: Path) -> dict:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _layer_guard(layer: str) -> str:
    return "${{ inputs.layer == '" + layer + "' }}"


def _guarded_by(condition: object, layer: str) -> bool:
    """The step runs only for ``layer``, whatever else its condition requires."""
    if not isinstance(condition, str):
        return False
    prefix = "${{ inputs.layer == '" + layer + "'"
    if condition == _layer_guard(layer):
        return True
    if not (condition.startswith(prefix + " && ") and condition.endswith(" }}")):
        return False
    # A top-level || would let another layer through despite the prefix.
    depth = 0
    for index, character in enumerate(condition):
        depth += {"(": 1, ")": -1}.get(character, 0)
        if depth == 0 and condition.startswith("||", index):
            return False
    return True


def test_launchers_are_manual_thin_callers_of_one_qualification_pipeline():
    for path, layer in LAUNCHER_LAYERS.items():
        workflow = _workflow(path)
        assert set(workflow["on"]) == {"workflow_dispatch"}, path
        dispatch = workflow["on"]["workflow_dispatch"]
        assert dispatch["inputs"]["target_sha"]["required"] is True
        assert workflow["permissions"] == {}
        assert list(workflow["jobs"]) == ["qualify"]
        job = workflow["jobs"]["qualify"]
        assert job["uses"] == "./.github/workflows/_qualification.yml"
        assert job["permissions"] == {"actions": "read", "contents": "read"}
        assert "secrets" not in job
        assert "runs-on" not in job
        assert job["with"]["layer"] == layer
        assert job["with"]["target_sha"] == "${{ inputs.target_sha }}"

    controller = _workflow(WORKFLOW)
    assert set(controller["on"]["workflow_dispatch"]["inputs"]) == {"target_sha"}
    assert set(controller["jobs"]["qualify"]["with"]) == {"layer", "target_sha"}


def test_qualification_pipeline_is_private_gated_and_exact_sha_bound():
    workflow = _workflow(QUALIFICATION_WORKFLOW)
    assert set(workflow["on"]) == {"workflow_call"}
    assert workflow["on"]["workflow_call"]["inputs"]["layer"]["required"] is True
    assert workflow["on"]["workflow_call"]["inputs"]["target_sha"]["required"] is True
    assert workflow["permissions"] == {}

    authorize = workflow["jobs"]["authorize"]
    assert "SYNTHRAN_CI_RUNNER" in authorize["runs-on"]
    assert not any("uses" in step for step in authorize["steps"])
    assert authorize["permissions"] == {"actions": "read", "contents": "read"}
    authorize_source = "\n".join(step.get("run", "") for step in authorize["steps"])
    assert "refs/heads/main" in authorize_source
    assert "REPOSITORY_PRIVATE" in authorize_source
    assert "repository is public" in authorize_source
    assert "actions/workflows/ci.yml/runs" in authorize_source
    assert "head_sha=" in authorize_source
    assert "status=success" in authorize_source
    assert "Unknown qualification layer" in authorize_source

    qualify = workflow["jobs"]["qualify"]
    assert qualify["needs"] == "authorize"
    assert qualify["runs-on"] == DUCKBURG_LABELS
    assert qualify["permissions"] == {"contents": "read"}
    assert "needs.authorize.result == 'success'" in qualify["if"]

    checkout = next(
        step
        for step in qualify["steps"]
        if step["name"] == "Check out exact target source"
    )
    assert checkout["with"]["ref"] == "${{ needs.authorize.outputs.target_sha }}"
    assert checkout["with"]["persist-credentials"] is False
    assert checkout["with"]["fetch-depth"] == 1

    workflow_text = QUALIFICATION_WORKFLOW.read_text(encoding="utf-8")
    assert "actions/setup-python@" not in workflow_text
    assert "workflow_control_sha" in workflow_text
    assert "target_source_sha" in workflow_text
    for path in (QUALIFICATION_WORKFLOW, *LAUNCHER_LAYERS):
        text = path.read_text(encoding="utf-8")
        for forbidden in (
            "deploy.sh",
            "teardown.sh",
            "reserve_sop.py",
            "reserve_r2lab.py",
            "run_deployment.sh",
            "playbooks/site.yml",
            "helm install",
            "helm upgrade",
            "helm uninstall",
            "kubectl apply",
            "kubectl delete",
            "--no-reservation",
        ):
            assert forbidden not in text, (path, forbidden)


def test_controller_layer_cannot_reach_live_campaign_entrypoints():
    steps = _workflow(QUALIFICATION_WORKFLOW)["jobs"]["qualify"]["steps"]
    shared = {
        "Check out exact target source",
        "Verify exact clean target source",
        "Bootstrap qualification controller from native Python 3.11",
        "Retain qualification evidence",
        "Remove disposable qualification bootstrap",
    }
    entrypoints = {
        "controller": ("synthran.qualification.controller", "-m nox"),
        "software": (
            "synthran.qualification.baseline",
            "synthran.qualification.campaign.software",
        ),
        "physical": (
            "synthran.qualification.baseline",
            "synthran.qualification.campaign.physical",
        ),
    }
    guarded: dict[str, list[str]] = {layer: [] for layer in entrypoints}
    for step in steps:
        name = step["name"]
        if name in shared:
            assert step.get("if") in (None, "${{ always() }}"), name
            for modules in entrypoints.values():
                assert not any(module in step.get("run", "") for module in modules)
            continue
        layer = next(
            (layer for layer in entrypoints if _guarded_by(step.get("if"), layer)),
            None,
        )
        assert layer is not None, f"layer-specific step {name!r} lacks a layer guard"
        guarded[layer].append(name)
        command = step.get("run", "")
        own = set(entrypoints[layer])
        for other, modules in entrypoints.items():
            if other != layer:
                assert not any(
                    module in command for module in modules if module not in own
                ), name

    assert "Controller-qualify all canonical rows" in guarded["controller"]
    assert guarded["software"] == [
        "Ensure SOP baseline before counted campaign",
        "Start canonical protected software campaign",
        *(
            f"RFSIM row {index}/9: {row['id']}"
            for index, row in enumerate(software_rows("qualification"), 1)
        ),
        "Finish canonical protected software campaign",
    ]
    assert guarded["physical"] == [
        "Ensure SOP baseline before physical campaign",
        "Run canonical protected physical campaign",
    ]


def test_qualification_pipeline_is_only_reachable_from_reviewed_launchers():
    callers = []
    for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
        workflow = _workflow(path)
        for job_name, job in workflow.get("jobs", {}).items():
            if "_qualification.yml" in str(job.get("uses", "")):
                callers.append((path, job_name))
    assert callers == sorted((path, "qualify") for path in LAUNCHER_LAYERS)


def test_only_reviewed_manual_workflows_can_target_self_hosted_runner():
    workflows = sorted((ROOT / ".github/workflows").glob("*.yml"))
    self_hosted_jobs = []

    switch_jobs = []

    for path in workflows:
        workflow = _workflow(path)
        for job_name, job in workflow.get("jobs", {}).items():
            runs_on = job.get("runs-on")
            labels = [runs_on] if isinstance(runs_on, str) else list(runs_on or [])
            if "self-hosted" in labels:
                self_hosted_jobs.append((path, job_name, labels))
            elif "duckburg" in str(runs_on):
                switch_jobs.append((path.name, job_name))

    assert self_hosted_jobs == [(QUALIFICATION_WORKFLOW, "qualify", DUCKBURG_LABELS)]
    # Source CI and the authorize job reach Duckburg only through the
    # SYNTHRAN_CI_RUNNER switch, pinned in tests/test_workflows.py.
    assert sorted(switch_jobs) == [
        ("_qualification.yml", "authorize"),
        ("ci.yml", "required"),
        ("release.yml", "release"),
    ]
    assert set(_workflow(QUALIFICATION_WORKFLOW)["on"]) == {"workflow_call"}
    for path in LAUNCHER_LAYERS:
        assert set(_workflow(path)["on"]) == {"workflow_dispatch"}


def test_controller_engine_routes_supported_rows_through_production_owners():
    source = (ROOT / "synthran/qualification/controller.py").read_text(encoding="utf-8")
    assert "resolve_scenario(raw_scenario, resolved_private)" in source
    assert (
        "render_production_inventory([str(resolved_private), str(staging)])" in source
    )
    assert "scenario.load_scenario(source, deployment_only=True)" in source
    assert "remote_mutation_performed" in source


def test_physical_controller_row_executes_production_inventory_and_redacts_private_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    policy = controller_qualification.load_policy()
    row = candidates.deployment_row_by_id("open5gs-srsran-r2lab-n320")
    identity = tmp_path / "controller-test-identity"
    identity.write_text("PRIVATE-KEY-SENTINEL\n", encoding="utf-8")
    monkeypatch.setenv("R2LAB_USERNAME", "controller-test-user")
    monkeypatch.setenv("R2LAB_IDENTITY_FILE", str(identity))

    addresses = {
        "sopnode-f2": "192.0.2.10",
        "sopnode-f3": "192.0.2.11",
    }
    with patch(
        "synthran.testbed.inventory.socket.gethostbyname",
        side_effect=lambda host: addresses[host],
    ):
        result = controller_qualification._render_supported_row(
            row,
            row_dir=tmp_path / "row",
            target_sha="a" * 40,
            workflow_control_sha="b" * 40,
            policy=policy,
        )

    assert result["status"] == "controller-qualified"
    assert result["remote_mutation_performed"] is False
    for name in controller_qualification.PUBLIC_INVENTORY_ARTIFACTS:
        artifact = tmp_path / "row" / name
        assert artifact.is_file(), name
        text = artifact.read_text(encoding="utf-8")
        assert "PRIVATE-KEY-SENTINEL" not in text
        assert str(identity) not in text
        assert "controller-test-user" not in text

    plan = yaml.safe_load(
        (tmp_path / "row/execution-plan.json").read_text(encoding="utf-8")
    )
    assert plan["remote_mutation_performed"] is False
    assert all(
        stage["executed"] is False
        for stage in plan["stages"]
        if stage["mutation"] == "forbidden-in-controller-qualification"
    )


def test_controller_preflight_retains_capability_without_secret_values(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    target_sha = "a" * 40
    control_sha = "b" * 40
    identity = tmp_path / "r2lab-private-key"
    identity.write_text("TOP-SECRET-KEY-MATERIAL\n", encoding="utf-8")
    monkeypatch.setenv("R2LAB_USERNAME", "qualification-user")
    monkeypatch.setenv("R2LAB_IDENTITY_FILE", str(identity))
    monkeypatch.setenv("POS_PASSWORD", "TOP-SECRET-POS-PASSWORD")

    monkeypatch.setattr(
        controller_qualification,
        "current_source_sha",
        lambda: target_sha,
    )
    monkeypatch.setattr(
        controller_qualification.shutil,
        "which",
        lambda name: f"/usr/bin/{name}",
    )
    monkeypatch.setattr(
        controller_qualification,
        "_run_read_only_command",
        lambda argv, timeout=15: {
            "returncode": 0,
            "output": f"{Path(argv[0]).name} version-ok",
        },
    )
    monkeypatch.setattr(
        controller_qualification.socket,
        "getaddrinfo",
        lambda host, port, type: [
            (2, 1, 6, "", ("192.0.2.20", 0)),
        ],
    )

    class _Connection:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, traceback):
            return False

    monkeypatch.setattr(
        controller_qualification.socket,
        "create_connection",
        lambda address, timeout: _Connection(),
    )

    output = tmp_path / "controller-preflight.json"
    result = controller_qualification.run_preflight(
        output=output,
        target_sha=target_sha,
        workflow_control_sha=control_sha,
    )

    assert result["status"] == "passed"
    assert result["target_source_sha"] == target_sha
    assert result["workflow_control_sha"] == control_sha
    assert result["remote_mutation_performed"] is False
    retained = output.read_text(encoding="utf-8")
    assert "TOP-SECRET-KEY-MATERIAL" not in retained
    assert "TOP-SECRET-POS-PASSWORD" not in retained
    assert "qualification-user" not in retained
    assert str(identity) not in retained
    assert identity.name in retained


def test_read_only_probe_output_is_redacted_before_it_is_recorded(monkeypatch):
    monkeypatch.setenv("POS_TOKEN", "TOP-SECRET-PROBE-TOKEN")
    monkeypatch.setattr(
        controller_qualification,
        "run_text",
        lambda argv, **kwargs: controller_qualification.subprocess.CompletedProcess(
            argv, 0, "version 1 TOP-SECRET-PROBE-TOKEN\n", ""
        ),
    )
    result = controller_qualification._run_read_only_command(
        ["git", "rev-parse", "HEAD"]
    )
    assert result == {"returncode": 0, "output": "version 1 <redacted>"}
