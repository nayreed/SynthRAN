"""Execute production profile assertions and fixture-backed syntax/task plans."""

import copy
import json
import shutil
import subprocess

import pytest
import yaml

from synthran.testbed.inventory import resolve_network_profile, resolve_topology
from synthran.testbed.state import build_ue_map, resolve_user_plane_targets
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


def _oai_ueransim_inputs(slices: dict[str, str]) -> dict:
    scenario = {
        "deployment": {
            "core": "oai",
            "ran": "ueransim",
            "platform": "rfsim",
            "network_profile": "default",
            "ues": list(slices),
            "ue_slices": slices,
            "nodes": {"core": "core-ci", "ran": "ran-ci"},
        }
    }
    profile, _ = resolve_network_profile(scenario["deployment"])
    topology = resolve_topology(scenario["deployment"])
    ue_map = resolve_user_plane_targets(
        scenario, profile, build_ue_map(scenario, profile), topology
    )
    return {"fiveg": profile, "synthran_topology": topology, "synthran_ue_map": ue_map}


@pytest.mark.parametrize(
    "slices,expected",
    [
        (
            {"uesim01": "slice1", "uesim02": "slice1", "uesim03": "slice1"},
            {"uesim01": 3},
        ),
        (
            {"uesim01": "slice1", "uesim02": "slice2", "uesim03": "slice1"},
            {"uesim01": 1, "uesim02": 1, "uesim03": 1},
        ),
    ],
)
def test_oai_ueransim_config_renders_one_values_file_per_group(
    tmp_path, slices, expected
):
    roles = tmp_path / "roles/5g/ueransim"
    shutil.copytree(ROOT / "deployment/roles/5g/ueransim", roles)
    playbooks = tmp_path / "playbooks"
    playbooks.mkdir()
    chart = tmp_path / "chart"
    inputs = _oai_ueransim_inputs(slices)
    variables = {
        **inputs,
        "ueransim_chart_path": str(chart),
        "ueransim_network": inputs["synthran_topology"]["network"],
        "ueransim_oai_network": inputs["synthran_topology"]["network"],
        "ran_node_name": "ran-ci",
        "bridge_enabled": False,
    }
    (tmp_path / "vars.yml").write_text(yaml.safe_dump(variables), encoding="utf-8")
    play = playbooks / "config.yml"
    play.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "gather_facts": False,
                    "tasks": [
                        {
                            "ansible.builtin.include_tasks": str(
                                roles / "config/tasks/config_oai.yml"
                            )
                        }
                    ],
                }
            ]
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            "ansible-playbook",
            "-i",
            "localhost,",
            "-c",
            "local",
            "-e",
            f"@{tmp_path / 'vars.yml'}",
            str(play),
        ],
        cwd=ROOT,
        env=fixture_environment(tmp_path),
        text=True,
        capture_output=True,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output

    rendered = sorted(path.name for path in (chart / "overrides").glob("values-*"))
    assert rendered == sorted(
        ["values-gnb-override.yaml"]
        + [f"values-{leader}-override.yaml" for leader in expected]
    )
    plmn = inputs["fiveg"]["plmn"]
    for leader, size in expected.items():
        values = yaml.safe_load(
            (chart / f"overrides/values-{leader}-override.yaml").read_text(
                encoding="utf-8"
            )
        )
        configuration = yaml.safe_load(values["ue"]["configuration"])
        suffix = inputs["fiveg"]["ues"][leader]["imsi_suffix"]
        assert configuration["supi"] == f"imsi-{plmn['mcc']}{plmn['mnc']}{suffix}"
        if size == 1:
            assert "command" not in values["ue"]
        else:
            assert values["ue"]["command"] == (
                f"./nr-ue -c ./config/ue-config.yaml -n {size}"
            )


def test_oai_ueransim_cleanup_removes_only_previous_ue_releases(tmp_path):
    tasks = yaml.safe_load(
        (ROOT / "deployment/roles/5g/ueransim/deploy/tasks/deploy_oai.yml").read_text(
            encoding="utf-8"
        )
    )
    uninstall = next(
        task
        for task in tasks
        if task.get("name") == "Uninstall existing UERANSIM UE releases"
    )
    expression = uninstall["loop"].strip()
    assert expression.startswith("{{") and expression.endswith("}}")
    releases = [
        {"name": "ueransim-gnb", "chart": "ueransim-2.0.17"},
        {"name": "ueransim-uesim01", "chart": "ueransim-2.0.17"},
        {"name": "ueransim-uesim17", "chart": "ueransim-2.0.17"},
        {"name": "ueransim-uesim02", "chart": "oai-nr-ue-2.1.0"},
        {"name": "oai-amf", "chart": "oai-amf-2.1.0"},
        {"name": "ueransim-uesim03-old", "chart": "ueransim-2.0.17"},
    ]
    selected = tmp_path / "selected.json"
    play = tmp_path / "cleanup.yml"
    play.write_text(
        yaml.safe_dump(
            [
                {
                    "hosts": "localhost",
                    "gather_facts": False,
                    "vars": {"ue_release_list": {"stdout": json.dumps(releases)}},
                    "tasks": [
                        {
                            "ansible.builtin.copy": {
                                "content": "{{ (" + expression[2:-2] + ") | to_json }}",
                                "dest": str(selected),
                                "mode": "0644",
                            }
                        }
                    ],
                }
            ]
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        ["ansible-playbook", "-i", "localhost,", "-c", "local", str(play)],
        cwd=ROOT,
        env=fixture_environment(tmp_path),
        text=True,
        capture_output=True,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(selected.read_text(encoding="utf-8")) == [
        "ueransim-uesim01",
        "ueransim-uesim17",
    ]


def test_each_ueransim_ue_wait_selects_its_own_release():
    tasks = ROOT / "deployment/roles/5g/ueransim/deploy/tasks"
    for name in ("sequential_ue_deploy_oai.yml", "sequential_ue_deploy_free5gc.yml"):
        document = yaml.safe_load((tasks / name).read_text(encoding="utf-8"))
        installs = [
            step["kubernetes.core.helm"]["name"]
            for task in document
            for step in task.get("block", [task])
            if "kubernetes.core.helm" in step
        ]
        waits = [
            task["kubernetes.core.k8s_info"]
            for task in document
            if "kubernetes.core.k8s_info" in task
        ]
        assert len(installs) == 1 and len(waits) == 1, name
        assert (
            f"app.kubernetes.io/instance={installs[0]}" in waits[0]["label_selectors"]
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
