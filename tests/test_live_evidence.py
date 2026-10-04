"""Retained software qualification rejects mixed, incomplete and cross-row evidence."""

import datetime as dt
import ipaddress
from pathlib import Path

import pytest

from synthran.testbed import acceptance, cluster_identity
from synthran.qualification.evidence import software as live_evidence
from synthran.qualification.policy import software as live_policy
from synthran.testbed.state import content_hash
from tests.platform.test_acceptance_contract import pod

SHA = "a" * 40


def fixture(run: Path, row_id="open5gs-srsran-rfsim", *, offset=0):
    row = live_policy.software_rows("debug", row_id)[0]
    deployment = live_evidence.canonical_deployment(row, 10)
    config_hash = content_hash(deployment)
    start = dt.datetime(2026, 10, 2, 10, tzinfo=dt.timezone.utc) + dt.timedelta(
        seconds=offset
    )

    def stamp(seconds):
        return (start + dt.timedelta(seconds=seconds)).isoformat()

    def write(name, value):
        live_policy.write_record(run / name, value)

    namespace = deployment["topology"]["namespace"]
    if row["core"] == "open5gs":
        core_labels = {"nf": "amf"}
    elif row["core"] == "free5gc":
        core_labels = {"app.kubernetes.io/name": "free5gc-amf"}
    else:
        core_labels = {"app.kubernetes.io/name": "oai-amf"}
    ran_name = {"srsran": "srsran-gnb", "oai": "oai-gnb", "ueransim": "ueransim-gnb"}[
        row["ran"]
    ]
    snapshot = {
        "namespace": namespace,
        "observed_at": stamp(20),
        "cluster_attestation": {"configuration_hash": config_hash},
        "pods": [
            pod(row["core"] + "-amf", core_labels, "amf", "sha256:" + "b" * 64),
            pod(
                ran_name,
                {"app.kubernetes.io/instance": ran_name},
                "gnb",
                "sha256:" + "c" * 64,
            ),
        ],
        "helm_releases": [],
    }
    files = [{"path": "deployment/example.yml", "sha256": "1" * 64}]
    manifest = {
        "schema_version": 1,
        "files": files,
        "sha256": content_hash(files),
        "file_count": 1,
    }
    implementation = {
        "execution_context": {"sha256": manifest["sha256"], "file_count": 1},
        "cluster_runtime": cluster_identity.selected_cluster_runtime(
            deployment, snapshot
        ),
    }
    write("bootstrap-evidence.json", {"host_preparation": "bootstrap"})
    write("transport-evidence.json", {"deployment_hash": config_hash})
    identity = {
        "schema_version": 2,
        "acceptance_schema_version": 1,
        "status": "accepted-testbed",
        "deployment": deployment,
        "implementation": implementation,
        "configuration_hash": config_hash,
        "implementation_identity_sha256": content_hash(implementation),
        "accepted_at": stamp(25),
        "prerequisite_evidence": acceptance.bind_prerequisite_evidence(
            run, config_hash
        ),
    }
    identity["deployment_hash"] = acceptance.accepted_deployment_hash(identity)
    bindings = []
    for ue in deployment["ues"]:
        address = str(
            ipaddress.ip_network(ue["address_cidr"], strict=False)[ue["index"] + 1]
        )
        interface = ue["tunnel"]["interface"]
        binding = {
            **{
                key: ue[key]
                for key in ("device", "index", "imsi", "slice", "sst", "sd", "dnn")
            },
            "namespace": namespace,
            "interface": interface,
            "address": address,
            "software_verified": True,
            "user_plane": {
                "verified": True,
                "method": "icmp_echo",
                "source_interface": interface,
                "source_address": address,
                "target_address": ue["user_plane_target"],
                "target_kind": ue.get("user_plane_probe", {}).get("kind"),
                "target_interface": ue.get("user_plane_probe", {}).get("interface"),
                "observed_at": stamp(20),
            },
        }
        if ue["tunnel"].get("identity_cli"):
            binding["identity"] = {
                "method": "nr-cli",
                "node": ue["tunnel"]["identity_node"],
                "rm_state": "RM-REGISTERED",
                "cm_state": "CM-CONNECTED",
                "pdu_session": 1,
                "dnn": ue["dnn"],
                "address": address,
                "interface": interface,
            }
        bindings.append(binding)
    live = {
        key: identity[key]
        for key in (
            "deployment_hash",
            "configuration_hash",
            "implementation_identity_sha256",
        )
    }
    live.update(
        {
            "schema_version": 2,
            "cluster_identity_verified": True,
            "bindings": bindings,
            "observed_at": stamp(20),
        }
    )
    calendar = {
        "id": "owned",
        "owner": "operator",
        "nodes": ["sopnode-f2", "sopnode-f3"],
        "start": "2026-10-02T09:00:00+00:00",
        "end": "2026-10-02T16:00:00+00:00",
        "status": "required-existing",
    }
    write("deployment-fingerprint.json", identity)
    write("live-deployment-evidence.json", live)
    write("acceptance-cluster.json", snapshot)
    write("execution-manifest.json", manifest)
    write(
        "provenance/controller.json",
        {"source": {"revision": SHA, "dirty_worktree": False}},
    )
    (run / "source-revision.txt").write_text(SHA + "\n")
    (run / "controller-exit-code").write_text("0\n")
    write(
        "qualification-row.json",
        {
            "schema": "synthran/software-row/v1",
            "row_id": row_id,
            "run_id": run.name,
            "target_source_sha": SHA,
            "minimum_remaining_minutes": 10,
            "reservation": calendar,
            "started_at": stamp(0),
            "deploy_completed_at": stamp(30),
            "teardown_completed_at": stamp(40),
        },
    )
    write(
        "reservation-authority.json",
        {
            "status": "ready",
            "selected_nodes": deployment["nodes"],
            "policies": {
                "provider": "disabled",
                "pos_calendar": "require-existing",
                "host_preparation": "bootstrap",
                "r2lab": "disabled",
            },
            "pos_calendar": calendar,
        },
    )
    write(
        "phase-timings.json",
        {
            "schema": "synthran/phase-timings/v1",
            "records": [
                {
                    "phase": phase,
                    "scope": scope,
                    "status": "success",
                    "started_at": stamp(1),
                    "completed_at": stamp(29),
                    "elapsed_seconds": 28,
                }
                for phase, scope in [
                    ("reservation", "sop"),
                    ("kubernetes_bootstrap", ""),
                    ("stack_deployment", ""),
                    ("verification", ""),
                ]
            ],
        },
    )
    write(
        "teardown-result.json",
        {
            "schema": "synthran/testbed-teardown/v1",
            "status": "torn-down",
            "run_id": run.name,
            "configuration_hash": config_hash,
            "deployment_hash": identity["deployment_hash"],
            "started_at": stamp(31),
            "completed_at": stamp(39),
            "phases": {
                name: {"status": state}
                for name, state in [
                    ("resources", "skipped"),
                    ("namespace", "succeeded"),
                    ("pos_calendar", "preserved"),
                    ("r2lab", "preserved"),
                ]
            },
        },
    )
    write(
        "namespace-absence.json",
        {
            "schema": "synthran/namespace-absence/v1",
            "run_id": run.name,
            "configuration_hash": config_hash,
            "namespace": namespace,
            "absent": True,
            "observed_at": stamp(35),
        },
    )
    return calendar


def mutate(run, name, action):
    value = live_policy.read_record(run / name)
    action(value)
    live_policy.write_record(run / name, value)


def test_valid_retained_row_is_offline_and_historical(tmp_path, monkeypatch):
    fixture(tmp_path)
    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **kw: pytest.fail("artifact validator invoked a process"),
    )
    result = live_evidence.validate_row(tmp_path, "open5gs-srsran-rfsim", SHA)
    assert result["status"] == "validated-and-torn-down"


@pytest.mark.parametrize(
    "name,action",
    [
        ("qualification-row.json", lambda x: x.update(target_source_sha="b" * 40)),
        ("qualification-row.json", lambda x: x.update(row_id="oai-oai-rfsim")),
        ("qualification-row.json", lambda x: x.update(run_id="other")),
        (
            "provenance/controller.json",
            lambda x: x["source"].update(dirty_worktree=True),
        ),
        (
            "deployment-fingerprint.json",
            lambda x: x.update(status="provisioning-complete"),
        ),
        ("deployment-fingerprint.json", lambda x: x["deployment"].update(core="oai")),
        ("live-deployment-evidence.json", lambda x: x["bindings"].pop()),
        (
            "live-deployment-evidence.json",
            lambda x: x["bindings"][0]["user_plane"].update(source_interface="eth0"),
        ),
        (
            "live-deployment-evidence.json",
            lambda x: x["bindings"][0].update(software_verified=False),
        ),
        (
            "live-deployment-evidence.json",
            lambda x: x.update(observed_at="2026-10-01T00:00:00+00:00"),
        ),
        ("acceptance-cluster.json", lambda x: x.update(namespace="other")),
        ("bootstrap-evidence.json", lambda x: x.update(tampered=True)),
        ("execution-manifest.json", lambda x: x["files"].clear()),
        (
            "reservation-authority.json",
            lambda x: x["policies"].update(pos_calendar="create"),
        ),
        (
            "reservation-authority.json",
            lambda x: x["pos_calendar"].update(owner="other"),
        ),
        ("phase-timings.json", lambda x: x["records"].pop()),
        ("phase-timings.json", lambda x: x["records"][0].update(status="failed")),
        (
            "phase-timings.json",
            lambda x: x["records"][0].update(elapsed_seconds=float("nan")),
        ),
        ("teardown-result.json", lambda x: x.update(status="cleanup-failed")),
        (
            "teardown-result.json",
            lambda x: x["phases"]["pos_calendar"].update(status="released"),
        ),
        ("namespace-absence.json", lambda x: x.update(absent=False)),
        ("namespace-absence.json", lambda x: x.update(namespace="wrong")),
    ],
)
def test_invalid_evidence_is_rejected(tmp_path, name, action):
    fixture(tmp_path)
    mutate(tmp_path, name, action)
    with pytest.raises(ValueError):
        live_evidence.validate_row(tmp_path, "open5gs-srsran-rfsim", SHA)


@pytest.mark.parametrize(
    "action",
    [
        lambda x: x["bindings"][0].pop("identity"),
        lambda x: x["bindings"][0]["identity"].update(method="pod-label"),
        lambda x: x["bindings"][0]["identity"].update(node="imsi-001010000009999"),
        lambda x: x["bindings"][0]["identity"].update(rm_state="RM-DEREGISTERED"),
        lambda x: x["bindings"][0]["identity"].update(dnn="streaming"),
        lambda x: x["bindings"][0]["identity"].update(address="12.1.1.250"),
        lambda x: x["bindings"][0]["identity"].update(interface="uesimtun1"),
    ],
)
def test_ueransim_binding_requires_its_node_identity_proof(tmp_path, action):
    fixture(tmp_path, "oai-ueransim-rfsim")
    live_evidence.validate_row(tmp_path, "oai-ueransim-rfsim", SHA)
    mutate(tmp_path, "live-deployment-evidence.json", action)
    with pytest.raises(ValueError):
        live_evidence.validate_row(tmp_path, "oai-ueransim-rfsim", SHA)


def test_full_campaign_requires_one_sha_canonical_order_and_cleanup(tmp_path):
    rows = []
    for index, row in enumerate(live_policy.software_rows("qualification")):
        run_id = f"run-{index}"
        calendar = fixture(tmp_path / "rows" / run_id, row["id"], offset=index * 60)
        rows.append({"row_id": row["id"], "run_id": run_id})
    campaign = {
        "schema": live_policy.CAMPAIGN_SCHEMA,
        "mode": "qualification",
        "status": "completed",
        "target_source_sha": SHA,
        "rows": rows,
        "reservation": calendar,
    }
    live_policy.write_record(tmp_path / "campaign.json", campaign)
    assert len(live_evidence.validate_campaign(tmp_path)["rows"]) == 9
    for changes in [
        {"mode": "debug"},
        {"rows": rows[:-1]},
        {"rows": list(reversed(rows))},
        {"rows": [rows[0]] * 9},
        {"target_source_sha": "b" * 40},
    ]:
        live_policy.write_record(tmp_path / "campaign.json", {**campaign, **changes})
        with pytest.raises(ValueError):
            live_evidence.validate_campaign(tmp_path)
    live_policy.write_record(tmp_path / "campaign.json", campaign)
    mutate(
        tmp_path / "rows/run-1",
        "qualification-row.json",
        lambda x: x.update(started_at="2026-10-02T10:00:05+00:00"),
    )
    with pytest.raises(ValueError, match="overlap"):
        live_evidence.validate_campaign(tmp_path)


def test_both_validators_share_timestamp_and_deployment_rules(tmp_path, monkeypatch):
    from synthran.qualification.evidence import physical as physical_evidence
    from synthran.qualification.policy import physical as physical_policy

    for module in (live_evidence, physical_evidence):
        with pytest.raises(ValueError, match="must include timezone"):
            module.timestamp("2026-10-02T10:00:00")
    offset = "2026-10-02T12:00:00+02:00"
    assert live_evidence.timestamp(offset).utcoffset() == dt.timedelta(hours=2)
    assert physical_evidence.timestamp(offset) == dt.datetime(
        2026, 10, 2, 10, tzinfo=dt.timezone.utc
    )
    assert physical_evidence.timestamp(offset).utcoffset() == dt.timedelta(0)
    for missing in ("", None, 5):
        with pytest.raises(ValueError, match="evidence timestamp is missing"):
            physical_evidence.timestamp(missing)

    software_row = live_policy.software_rows("debug", "oai-oai-rfsim")[0]
    physical_row = physical_policy.physical_rows("n300", "debug", "oai-oai-r2lab-n300")[
        0
    ]
    expected = (
        live_evidence.canonical_deployment(software_row, 10),
        physical_evidence.canonical_deployment(physical_row, 10),
    )
    monkeypatch.chdir(tmp_path)
    assert (
        live_evidence.canonical_deployment(software_row, 10),
        physical_evidence.canonical_deployment(physical_row, 10),
    ) == expected
    assert Path.cwd() == tmp_path
    assert expected[0]["platform"] == "rfsim"
    assert expected[1]["platform"] == "r2lab"
