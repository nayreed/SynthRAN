"""Execute production profile assertions and fixture-backed syntax/task plans."""

import copy
import shutil
import subprocess

import pytest
import yaml

from tests.deployment.ansible_fixtures import ROOT, fixture_environment, run_fixture


@pytest.mark.parametrize(
    "core,invalid",
    [("open5gs", False), ("free5gc", False), ("open5gs", True), ("free5gc", True)],
)
def test_production_profile_validator(core, invalid, tmp_path):
    profile = {
        "plmn": {"mcc": "001", "mnc": "01", "tac": "1"},
        "slices": [
            {
                "name": "slice1",
                "sst": "1",
                "sd": "EMPTY",
                "dnn": "internet",
                "ip_prefix": "12.1.1",
            },
            {
                "name": "slice2",
                "sst": "1",
                "sd": "100000",
                "dnn": "streaming",
                "ip_prefix": "14.1.1",
            },
        ],
        "ues": {
            "uesim01": {"imsi_suffix": "0000000001", "slice": "slice1"},
            "uesim02": {"imsi_suffix": "0000000002", "slice": "slice2"},
        },
    }
    if invalid and core == "open5gs":
        extra = copy.deepcopy(profile["slices"][1])
        extra.update(name="slice3", sd="200000", dnn="extra", ip_prefix="16.1.1")
        profile["slices"].append(extra)
    if invalid and core == "free5gc":
        profile["ues"]["uesim01"]["slice"] = "missing-slice"
    play = tmp_path / "profile.yml"
    play.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "gather_facts": False,
                    "vars": {"fiveg": profile},
                    "tasks": [
                        {
                            "ansible.builtin.include_tasks": str(
                                ROOT
                                / f"deployment/roles/5g/{core}/config/tasks/validate_profile.yml"
                            )
                        }
                    ],
                }
            ]
        )
    )
    result = subprocess.run(
        ["ansible-playbook", "-i", "localhost,", "-c", "local", str(play)],
        cwd=ROOT,
        env=fixture_environment(tmp_path),
        text=True,
        capture_output=True,
    )
    output = result.stdout + result.stderr
    if invalid:
        assert result.returncode != 0, output
        expected = (
            "must therefore define exactly two slices"
            if core == "open5gs"
            else "ue.value.slice in fiveg.slices"
        )
        assert expected in output, output
    else:
        assert result.returncode == 0, output


@pytest.mark.parametrize(
    "script",
    [
        "core_network_syntax.sh",
        "srsran_network_syntax.sh",
        "physical_ue_syntax.sh",
        "physical_verifier_syntax.sh",
    ],
)
def test_production_playbook_syntax(script, reference_root, tmp_path):
    assert reference_root.is_dir()
    run_fixture(script, tmp_path)


def test_bootstrap_syntax_and_task_plan(reference_root, tmp_path):
    assert reference_root.is_dir()
    run_fixture("bootstrap_fixture.sh", tmp_path)
    run_fixture("bootstrap_syntax.sh", tmp_path)
    run_fixture("bootstrap_task_plan.sh", tmp_path)


def test_teardown_secret_boundary():
    shell = (ROOT / "teardown.sh").read_text()
    release = (ROOT / "synthran/testbed/reservation/release.py").read_text()
    assert "SYNTHRAN_R2LAB_PASSWORD_FD" in shell
    assert "set -a" not in shell
    assert 'os.environ.pop("SYNTHRAN_R2LAB_PASSWORD_FD"' in release


def test_ueransim_deploy_role_resolves_the_chart_path(tmp_path):
    # network.yml loads both roles with include_role, which keeps role
    # defaults private; run the real defaults, vars and meta in that shape.
    roles = tmp_path / "roles"
    source = ROOT / "deployment/roles/5g/ueransim"
    target = roles / "5g/ueransim"
    for part in (
        "defaults",
        "config/defaults",
        "config/vars",
        "config/meta",
        "deploy/meta",
    ):
        if (source / part).is_dir():
            shutil.copytree(source / part, target / part)
    for role in ("config", "deploy"):
        tasks = target / role / "tasks"
        tasks.mkdir(parents=True)
        (tasks / "main.yml").write_text(
            yaml.safe_dump(
                [
                    {
                        "ansible.builtin.debug": {
                            "msg": f"{role}={{{{ ueransim_chart_path }}}}"
                        }
                    }
                ]
            )
        )
    play = tmp_path / "ueransim.yml"
    play.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "gather_facts": False,
                    "tasks": [
                        {
                            "ansible.builtin.include_role": {
                                "name": "5g/ueransim/config"
                            }
                        },
                        {
                            "ansible.builtin.include_role": {
                                "name": "5g/ueransim/deploy"
                            }
                        },
                    ],
                }
            ]
        )
    )
    result = subprocess.run(
        ["ansible-playbook", "-i", "localhost,", "-c", "local", str(play)],
        cwd=ROOT,
        env={**fixture_environment(tmp_path), "ANSIBLE_ROLES_PATH": str(roles)},
        text=True,
        capture_output=True,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    for role in ("config", "deploy"):
        assert f"{role}=/root/free5gc-helm/charts/ueransim" in output, output


def test_failed_ueransim_release_reports_its_pod_evidence(tmp_path):
    evidence = (
        ROOT / "deployment/roles/5g/ueransim/deploy/tasks/helm_failure_evidence.yml"
    )
    play = tmp_path / "helm-failure.yml"
    play.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "gather_facts": False,
                    "tasks": [
                        {
                            "block": [
                                {
                                    "ansible.builtin.fail": {
                                        "msg": "Error: context deadline exceeded"
                                    }
                                }
                            ],
                            "rescue": [
                                {
                                    "ansible.builtin.include_tasks": str(evidence),
                                    "vars": {
                                        "helm_failure": "{{ ansible_failed_result }}",
                                        "evidence_release": "ueransim-gnb",
                                        "evidence_selector": "app=ueransim,component=gnb",
                                        "evidence_namespace": "oai",
                                    },
                                }
                            ],
                        }
                    ],
                }
            ]
        )
    )
    result = subprocess.run(
        ["ansible-playbook", "-i", "localhost,", "-c", "local", str(play)],
        cwd=ROOT,
        env=fixture_environment(tmp_path),
        text=True,
        capture_output=True,
    )
    output = result.stdout + result.stderr
    assert result.returncode != 0, output
    assert (
        "Helm release ueransim-gnb did not become ready: "
        "Error: context deadline exceeded"
    ) in output, output
    for section in ("--- pods in oai ---", "--- recent events in oai ---"):
        assert section in output, output


def test_each_ueransim_ue_wait_selects_its_own_release():
    tasks = ROOT / "deployment/roles/5g/ueransim/deploy/tasks"
    for name in ("sequential_ue_deploy_oai.yml", "sequential_ue_deploy_free5gc.yml"):
        waits = [
            task["kubernetes.core.k8s_info"]
            for task in yaml.safe_load((tasks / name).read_text(encoding="utf-8"))
            if "kubernetes.core.k8s_info" in task
        ]
        assert len(waits) == 1, name
        assert (
            "app.kubernetes.io/instance=ueransim-{{ ue_item.key | lower }}"
            in waits[0]["label_selectors"]
        ), f"{name}: the readiness wait can match another UE release"


def test_every_ueransim_helm_install_reports_a_failed_release():
    tasks = ROOT / "deployment/roles/5g/ueransim/deploy/tasks"
    for name in (
        "deploy_oai.yml",
        "deploy_free5gc.yml",
        "sequential_ue_deploy_oai.yml",
        "sequential_ue_deploy_free5gc.yml",
    ):
        for task in yaml.safe_load((tasks / name).read_text(encoding="utf-8")):
            inner = task.get("block", [task])
            if any("kubernetes.core.helm" in step for step in inner):
                rescue = task.get("rescue", [])
                assert any(
                    step.get("ansible.builtin.include_tasks")
                    == "helm_failure_evidence.yml"
                    for step in rescue
                ), f"{name}: Helm install without failure evidence"
