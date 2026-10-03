"""Physical qualification evidence must be offline, row-bound and cleanup-complete."""

import copy
import datetime as dt
import ipaddress
from pathlib import Path

import pytest

from synthran.testbed import acceptance, cluster_identity
from synthran.qualification.evidence import physical as physical_evidence
from synthran.qualification.policy import physical as physical_policy
from synthran.testbed.state import content_hash
from synthran.qualification.policy.software import read_record, write_record
from tests.platform.test_acceptance_contract import pod

SHA = "a" * 40


def fixture(run: Path, row_id="open5gs-srsran-r2lab-n300", *, offset=0):
    row = next(
        item
        for radio in physical_policy.RADIO_UNITS
        for item in physical_policy.physical_rows(radio, "qualification")
        if item["id"] == row_id
    )
    deployment = physical_evidence.canonical_deployment(row, 10)
    config_hash = content_hash(deployment)
    start = dt.datetime(2026, 10, 2, 10, tzinfo=dt.timezone.utc) + dt.timedelta(
        seconds=offset
    )

    def stamp(seconds):
        return (start + dt.timedelta(seconds=seconds)).isoformat()

    def write(name, value):
        write_record(run / name, value)

    namespace = deployment["topology"]["namespace"]
    core_labels = {
        "open5gs": {"nf": "amf"},
        "free5gc": {"app.kubernetes.io/name": "free5gc-amf"},
        "oai": {"app.kubernetes.io/name": "oai-amf"},
    }[row["core"]]
    ran_name = {"srsran": "srsran-gnb", "oai": "oai-gnb"}[row["ran"]]
    snapshot = {
        "namespace": namespace,
        "observed_at": stamp(26),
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
        "accepted_at": stamp(29),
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
        tunnel = ue["tunnel"]
        bindings.append(
            {
                **{
                    key: ue[key]
                    for key in ("device", "index", "imsi", "slice", "sst", "sd", "dnn")
                },
                "host": tunnel["host"],
                "interface": tunnel["interface"],
                "mode": tunnel["mode"],
                "mbim_session": tunnel.get("mbim_session"),
                "address": address,
                "modem_verified": True,
                "user_plane": {
                    "verified": True,
                    "method": "icmp_echo",
                    "source_interface": tunnel["interface"],
                    "source_address": address,
                    "target_address": ue["user_plane_target"],
                    "target_kind": ue.get("user_plane_probe", {}).get("kind"),
                    "target_interface": ue.get("user_plane_probe", {}).get("interface"),
                    "observed_at": stamp(26),
                },
            }
        )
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
            "observed_at": stamp(26),
        }
    )
    calendar = {
        "id": "pos-44",
        "owner": "operator",
        "nodes": ["sopnode-f2", "sopnode-f3"],
        "start": "2026-10-02T09:00:00+00:00",
        "end": "2026-10-02T16:00:00+00:00",
        "status": "required-existing",
    }
    r2 = {
        "id": 91,
        "slice_name": "operator",
        "t_from": "2026-10-02T09:00:00+00:00",
        "t_until": "2026-10-02T16:00:00+00:00",
        "start_epoch": int(
            dt.datetime(2026, 10, 2, 9, tzinfo=dt.timezone.utc).timestamp()
        ),
        "end_epoch": int(
            dt.datetime(2026, 10, 2, 16, tzinfo=dt.timezone.utc).timestamp()
        ),
    }
    r2_record = {
        "status": "reused",
        "policy_mode": "require-existing",
        "provider_lease": r2,
    }
    discovery = {
        "schema": physical_policy.RESOURCE_DISCOVERY_SCHEMA,
        "status": "matched",
        "placement": deployment["nodes"],
        "required_resources": list(dict.fromkeys(deployment["nodes"].values())),
        "discovered_resources": list(dict.fromkeys(deployment["nodes"].values())),
        "remote_mutation_performed": False,
    }
    authority_snapshot = {
        "schema": physical_policy.AUTHORITY_SNAPSHOT_SCHEMA,
        "status": "ready",
        "minimum_remaining_minutes": 10,
        "pos": physical_policy.reservation_identity(calendar),
        "r2lab": r2,
        "remaining_minutes": {"pos": 300, "r2lab": 300, "overlap": 300},
        "remote_mutation_performed": False,
    }

    write("deployment-fingerprint.json", identity)
    write("live-deployment-evidence.json", live)
    write("acceptance-cluster.json", snapshot)
    write("execution-manifest.json", manifest)
    write(
        "provenance/controller.json",
        {"source": {"revision": SHA, "dirty_worktree": False}},
    )
    (run / "source-revision.txt").write_text(SHA + "\n", encoding="utf-8")
    (run / "controller-exit-code").write_text("0\n", encoding="utf-8")
    write(
        "qualification-row.json",
        {
            "schema": physical_evidence.ROW_SCHEMA,
            "row_id": row_id,
            "radio_unit": row["radio_unit"],
            "run_id": run.name,
            "target_source_sha": SHA,
            "minimum_remaining_minutes": 10,
            "resource_discovery": discovery,
            "authority": authority_snapshot,
            "started_at": stamp(0),
            "deploy_completed_at": stamp(35),
            "teardown_completed_at": stamp(45),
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
                "r2lab": "require-existing",
            },
            "pos_calendar": calendar,
            "r2lab": r2_record,
            "host_preparation": {"mode": "bootstrap", "mutations": []},
        },
    )
    write("r2lab-lease.json", r2_record)
    for host in dict.fromkeys(deployment["nodes"].values()):
        write(
            f"sop-preflight-{host}.json",
            {"host_preparation": "bootstrap", "host": host},
        )
        write(
            f"sop-bootstrap-classification-{host}.json",
            {"host_preparation": "bootstrap", "classification": "healthy"},
        )
        write(
            f"provenance/host-{host}.json",
            {
                "schema_version": 2,
                "host": host,
                "host_preparation": "bootstrap",
                "uhd": "UHD 4.7.0" if host == deployment["nodes"]["ran"] else "",
            },
        )
    if row["ran"] == "oai":
        write(
            "provenance/oai-n3xx-rf-health.json",
            {
                "schema_version": 1,
                "radio": row["radio_unit"],
                "rf_ready": True,
                "signal": "RU 0 rf device ready",
                "ran_container": "gnb",
            },
        )
        if row["radio_unit"] == "n320":
            write(
                "provenance/oai-n320-network-readiness.json",
                {
                    "schema_version": 1,
                    "sfp0": {
                        "ip": "192.168.235.105",
                        "mac": "00:11:22:33:44:55",
                        "neighbor_mac": "00:11:22:33:44:55",
                        "reachable": True,
                    },
                    "sfp1": {
                        "ip": "192.168.235.106",
                        "mac": "00:11:22:33:44:66",
                        "neighbor_mac": "00:11:22:33:44:66",
                        "reachable": True,
                    },
                },
            )
            write(
                "provenance/oai-n320-runtime.json",
                {
                    "schema_version": 2,
                    "rf_ready": True,
                    "n2": {"signal": "Received NGSetupResponse from AMF"},
                    "imageID": "docker-pullable://x@sha256:" + "d" * 64,
                    "sources": {
                        "helper_revision": "1" * 40,
                        "charts_revision": "2" * 40,
                    },
                },
            )
    else:
        write(
            "provenance/srsran-ran-health.json",
            {
                "schema_version": 5,
                "radio": row["radio_unit"],
                "restart_count_before": 0,
                "restart_count_after": 0,
                "ng_setup_signal": "NGSetupResponse",
                "live_n2_sctp_before": "ESTAB",
                "live_n2_sctp_after": "ESTAB",
                "persistent_failure_families": [],
                "live_image_digest": "sha256:" + "d" * 64,
            },
        )

    phase_windows = [
        ("reservation", "sop", 1, 4),
        ("kubernetes_bootstrap", "", 5, 8),
        ("r2lab_rru_setup", "", 10, 12),
        ("ue_setup", "", 13, 15),
        ("stack_deployment", "", 16, 23),
        ("verification", "", 24, 34),
    ]
    write(
        "phase-timings.json",
        {
            "schema": "synthran/phase-timings/v1",
            "records": [
                {
                    "phase": phase,
                    "scope": scope,
                    "status": "success",
                    "started_at": stamp(first),
                    "completed_at": stamp(last),
                    "elapsed_seconds": last - first,
                }
                for phase, scope, first, last in phase_windows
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
            "started_at": stamp(36),
            "completed_at": stamp(44),
            "phases": {
                name: {"status": state}
                for name, state in [
                    ("resources", "succeeded"),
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
            "observed_at": stamp(40),
        },
    )
    (run / f"r2lab-rru-{row['radio_unit']}-teardown-stop.log").write_text(
        f"phase=teardown\nrru={row['radio_unit']}\nexpected_rc=1\nrc=1\n",
        encoding="utf-8",
    )
    for ue in deployment["ues"]:
        tunnel = ue["tunnel"]
        session = "0" if tunnel["mode"] == "mbim" else ""
        (run / f"r2lab-ue-{ue['device']}-teardown-stop.log").write_text(
            "phase=teardown\n"
            f"device={ue['device']}\n"
            f"mode={tunnel['mode']}\n"
            "outcome=stopped\n"
            "interface=wwan0\n"
            f"mbim_session={session}\n",
            encoding="utf-8",
        )
    return {
        "row": row,
        "pos": authority_snapshot["pos"],
        "r2lab": r2,
        "transport": [ue["tunnel"]["mode"] for ue in deployment["ues"]],
    }


def mutate(run, name, action):
    value = read_record(run / name)
    action(value)
    write_record(run / name, value)


def test_valid_physical_row_is_artifact_only(tmp_path, monkeypatch):
    fixture(tmp_path)
    monkeypatch.setattr(
        "subprocess.run",
        lambda *a, **kw: pytest.fail("physical artifact validator invoked a process"),
    )
    result = physical_evidence.validate_row(tmp_path, "open5gs-srsran-r2lab-n300", SHA)
    assert result["status"] == "validated-and-torn-down"
    assert result["transport"][0]["interface"] == "wwan0"


@pytest.mark.parametrize(
    "name,action",
    [
        ("qualification-row.json", lambda x: x.update(target_source_sha="b" * 40)),
        (
            "qualification-row.json",
            lambda x: x["resource_discovery"].update(status="missing"),
        ),
        (
            "qualification-row.json",
            lambda x: x["authority"]["remaining_minutes"].update(overlap=1),
        ),
        ("deployment-fingerprint.json", lambda x: x["deployment"].update(core="oai")),
        ("live-deployment-evidence.json", lambda x: x["bindings"].pop()),
        (
            "live-deployment-evidence.json",
            lambda x: x["bindings"][0]["user_plane"].update(source_interface="eth0"),
        ),
        (
            "live-deployment-evidence.json",
            lambda x: x["bindings"][0].update(modem_verified=False),
        ),
        (
            "reservation-authority.json",
            lambda x: x["policies"].update(r2lab="book"),
        ),
        (
            "reservation-authority.json",
            lambda x: x["r2lab"]["provider_lease"].update(id=999),
        ),
        ("phase-timings.json", lambda x: x["records"].pop()),
        (
            "phase-timings.json",
            lambda x: x["records"][2].update(started_at=x["records"][0]["started_at"]),
        ),
        ("teardown-result.json", lambda x: x.update(status="cleanup-failed")),
        (
            "teardown-result.json",
            lambda x: x["phases"]["r2lab"].update(status="released"),
        ),
        ("namespace-absence.json", lambda x: x.update(absent=False)),
    ],
)
def test_invalid_physical_evidence_is_rejected(tmp_path, name, action):
    fixture(tmp_path)
    mutate(tmp_path, name, action)
    with pytest.raises((ValueError, KeyError)):
        physical_evidence.validate_row(tmp_path, "open5gs-srsran-r2lab-n300", SHA)


def test_oai_n300_requires_retained_rf_health(tmp_path):
    fixture(tmp_path, "oai-oai-r2lab-n300")
    (tmp_path / "provenance/oai-n3xx-rf-health.json").unlink()
    with pytest.raises((ValueError, FileNotFoundError)):
        physical_evidence.validate_row(tmp_path, "oai-oai-r2lab-n300", SHA)


def test_oai_n320_requires_dual_sfp_and_runtime_attestation(tmp_path):
    fixture(tmp_path, "oai-oai-r2lab-n320")
    mutate(
        tmp_path,
        "provenance/oai-n320-network-readiness.json",
        lambda x: x["sfp1"].update(reachable=False),
    )
    with pytest.raises(ValueError, match="sfp1"):
        physical_evidence.validate_row(tmp_path, "oai-oai-r2lab-n320", SHA)


def rejection(root: Path, row, radio):
    root.mkdir(parents=True, exist_ok=True)
    write_record(
        root / f"{row['id']}.json",
        {
            "schema": physical_evidence.REJECTION_SCHEMA,
            "status": "expected-reject",
            "row_id": row["id"],
            "radio_unit": radio,
            "target_source_sha": SHA,
            "reason": physical_policy.CANONICAL_REJECTION,
            "remote_mutation_performed": False,
        },
    )


def radio_campaign(root: Path, radio: str, *, offset=0):
    rows = []
    authority = None
    for index, row in enumerate(physical_policy.physical_rows(radio, "qualification")):
        run_id = f"{radio}-run-{index}"
        info = fixture(
            root / "rows" / run_id,
            row["id"],
            offset=offset + index * 60,
        )
        rows.append({"row_id": row["id"], "run_id": run_id})
        authority = {"pos": info["pos"], "r2lab": info["r2lab"]}
    rejected = physical_policy.unsupported_rows(radio)
    for row in rejected:
        rejection(root / "rejections", row, radio)
    write_record(
        root / "campaign.json",
        {
            "schema": physical_evidence.CAMPAIGN_SCHEMA,
            "mode": "qualification",
            "status": "completed",
            "target_source_sha": SHA,
            "radio_unit": radio,
            "rows": rows,
            "rejections": [row["id"] for row in rejected],
            "authority": authority,
        },
    )


def test_radio_campaign_requires_six_rows_three_rejects_and_cleanup(tmp_path):
    radio_campaign(tmp_path, "n300")
    report = physical_evidence.validate_radio_campaign(tmp_path)
    assert len(report["rows"]) == 6
    assert len(report["rejections"]) == 3
    campaign = read_record(tmp_path / "campaign.json")
    campaign["mode"] = "debug"
    write_record(tmp_path / "campaign.json", campaign)
    with pytest.raises(ValueError, match="debug"):
        physical_evidence.validate_radio_campaign(tmp_path)


def test_final_gate_requires_same_sha_two_radios_and_mbim_qmi(tmp_path):
    n300 = tmp_path / "n300"
    n320 = tmp_path / "n320"
    radio_campaign(n300, "n300")
    radio_campaign(n320, "n320", offset=500)
    result = physical_evidence.validate_gate([n300, n320])
    assert result["status"] == "physical-qualified"
    assert {item["mode"] for item in result["transport_coverage"]} >= {
        "mbim",
        "qmi",
    }

    mutate(
        n320,
        "campaign.json",
        lambda x: x.update(target_source_sha="b" * 40),
    )
    with pytest.raises(ValueError, match="same target SHA"):
        physical_evidence.validate_gate([n300, n320])


def test_radio_campaign_rejects_partial_and_out_of_order_rows(tmp_path):
    partial = tmp_path / "partial"
    radio_campaign(partial, "n300")
    campaign = read_record(partial / "campaign.json")
    campaign["rows"] = campaign["rows"][:-1]
    write_record(partial / "campaign.json", campaign)
    with pytest.raises(ValueError, match="six supported rows in canonical order"):
        physical_evidence.validate_radio_campaign(partial)

    out_of_order = tmp_path / "out-of-order"
    radio_campaign(out_of_order, "n320")
    campaign = read_record(out_of_order / "campaign.json")
    campaign["rows"][0], campaign["rows"][1] = (
        campaign["rows"][1],
        campaign["rows"][0],
    )
    write_record(out_of_order / "campaign.json", campaign)
    with pytest.raises(ValueError, match="six supported rows in canonical order"):
        physical_evidence.validate_radio_campaign(out_of_order)


def test_final_gate_rejects_duplicate_radio_campaigns(tmp_path):
    n300 = tmp_path / "n300"
    radio_campaign(n300, "n300")
    with pytest.raises(ValueError, match="one N300 and one N320"):
        physical_evidence.validate_gate([n300, n300])


def test_final_gate_rejects_duplicate_transport_witnesses(tmp_path, monkeypatch):
    n300 = tmp_path / "n300"
    n320 = tmp_path / "n320"
    radio_campaign(n300, "n300")
    radio_campaign(n320, "n320", offset=500)

    reports = {
        "n300": physical_evidence.validate_radio_campaign(n300),
        "n320": physical_evidence.validate_radio_campaign(n320),
    }
    reports["n300"] = copy.deepcopy(reports["n300"])
    reports["n300"]["transport_coverage"].append(
        copy.deepcopy(reports["n300"]["transport_coverage"][0])
    )

    monkeypatch.setattr(
        physical_evidence,
        "validate_radio_campaign",
        lambda root: reports[root.name],
    )
    with pytest.raises(ValueError, match="duplicate witnesses"):
        physical_evidence.validate_gate([n300, n320])
