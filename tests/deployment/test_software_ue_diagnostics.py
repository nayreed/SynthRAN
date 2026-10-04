#!/usr/bin/env python3
"""Behavioral regression checks for stage-specific software-UE diagnostics."""

from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable


ROOT = Path(__file__).resolve().parents[2]


class CheckError(RuntimeError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise CheckError(message)


def done(argv: list[str], rc: int = 0, out: str = "", err: str = ""):
    return subprocess.CompletedProcess(argv, rc, out, err)


def load_probe():
    path = ROOT / "deployment/scripts/probe_software_ues.py"
    spec = importlib.util.spec_from_file_location("probe_software_ues_issue115", path)
    require(
        spec is not None and spec.loader is not None, "cannot load software UE probe"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def manifest() -> dict[str, Any]:
    return {
        "deployment": {
            "platform": "rfsim",
            "ran": "oai",
            "topology": {"namespace": "oai"},
            "ues": [
                {
                    "device": "uesim01",
                    "index": 1,
                    "imsi": "001010000000001",
                    "slice": "slice1",
                    "sst": "1",
                    "sd": "EMPTY",
                    "dnn": "internet",
                    "address_cidr": "12.1.1.0/24",
                    "user_plane_target": "12.1.1.1",
                    "user_plane_probe": {
                        "kind": "session-network-gateway",
                        "address": "12.1.1.1",
                    },
                    "tunnel": {
                        "namespace": "oai",
                        "interface": "oaitun_ue1",
                        "pod_name_prefix": "oai-nr-ue-",
                    },
                }
            ],
        }
    }


def pod(*, phase: str = "Running", ready: bool = True) -> dict[str, Any]:
    return {
        "metadata": {
            "name": "oai-nr-ue-abc",
            "labels": {"app.kubernetes.io/instance": "oai-nr-ue"},
        },
        "spec": {"containers": [{"name": "nr-ue"}]},
        "status": {
            "phase": phase,
            "conditions": [{"type": "Ready", "status": "True" if ready else "False"}],
            "containerStatuses": [
                {
                    "name": "nr-ue",
                    "ready": ready,
                    "restartCount": 0,
                    "state": {"running": {"startedAt": "fixture"}}
                    if phase == "Running"
                    else {},
                }
            ],
        },
    }


def router(case: str) -> Callable[[list[str]], subprocess.CompletedProcess[str]]:
    pods: list[dict[str, Any]]
    if case == "pod-absent":
        pods = []
    elif case == "pod-not-running":
        pods = [pod(phase="Pending", ready=False)]
    elif case == "pod-not-ready":
        pods = [pod(phase="Running", ready=False)]
    else:
        pods = [pod()]

    def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
        command = list(argv)

        if command[:4] == ["kubectl", "get", "pods", "-n"]:
            return done(command, out=json.dumps({"items": pods}))

        if command[:2] == ["helm", "status"]:
            if case == "helm-release-absent":
                return done(command, rc=1, err="release: not found")
            return done(command, out=json.dumps({"info": {"status": "deployed"}}))

        if command[:2] == ["kubectl", "exec"]:
            if command[-4:] == ["ip", "-o", "link", "show"]:
                if case == "exec-failed":
                    return done(command, rc=126, err="container exec unavailable")
                if case == "tunnel-absent":
                    return done(command, out="1: lo: <LOOPBACK> mtu 65536\n")
                return done(
                    command,
                    out="1: lo: <LOOPBACK> mtu 65536\n7: oaitun_ue1: <POINTOPOINT,UP> mtu 1500\n",
                )

            if "addr" in command and "dev" in command:
                if case == "address-query-failed":
                    return done(command, rc=2, err="ip addr failed")
                if case == "tunnel-no-ipv4":
                    return done(command, out="")
                address = "14.1.1.2" if case == "slice-address-mismatch" else "12.1.1.2"
                return done(
                    command,
                    out=f"7: oaitun_ue1    inet {address}/24 scope global oaitun_ue1\n",
                )

            if command[-5:-1] == ["ip", "-4", "-o", "addr"]:
                return done(
                    command,
                    out="7: oaitun_ue1    inet 12.1.1.2/24 scope global oaitun_ue1\n",
                )

            if "ping" in command:
                if case == "user-plane-failed":
                    return done(command, rc=1, err="100% packet loss")
                return done(command, out="1 packets transmitted, 1 received")

        if command[:2] == ["kubectl", "logs"]:
            return done(command, out="token=super-secret-value\nnormal UE log line\n")

        raise CheckError(f"unhandled command for {case}: {command}")

    return run


def stage_checks() -> None:
    probe = load_probe()
    cases = [
        "helm-release-absent",
        "pod-absent",
        "pod-not-running",
        "pod-not-ready",
        "exec-failed",
        "tunnel-absent",
        "address-query-failed",
        "tunnel-no-ipv4",
        "slice-address-mismatch",
        "user-plane-failed",
    ]

    for case in cases:
        probe._run = router(case)
        with tempfile.TemporaryDirectory(
            prefix="synthran-software-ue-diagnostics-"
        ) as value:
            evidence = Path(value) / "failure.json"
            try:
                probe.probe_selected_bindings(
                    manifest(),
                    evidence_path=str(evidence),
                )
            except probe.ProbeFailure as exc:
                require(exc.stage == case, f"{case}: got stage {exc.stage!r}")
            else:
                raise CheckError(f"{case}: probe unexpectedly succeeded")

            require(evidence.exists(), f"{case}: no retained evidence")
            document = json.loads(evidence.read_text(encoding="utf-8"))
            require(document["stage"] == case, f"{case}: evidence stage mismatch")
            require(
                document["device"] == "uesim01", f"{case}: evidence device mismatch"
            )
            serialized = evidence.read_text(encoding="utf-8")
            require(
                "super-secret-value" not in serialized, f"{case}: evidence leaked token"
            )
            require(
                "<redacted>" in serialized or not document.get("runtime"),
                f"{case}: token was not redacted",
            )

    probe._run = router("success")
    bindings = probe.probe_selected_bindings(manifest())
    require(len(bindings) == 1, "success case did not return one binding")
    require(bindings[0]["device"] == "uesim01", "success case returned wrong device")
    require(bindings[0]["address"] == "12.1.1.2", "success case returned wrong address")
    require(
        bindings[0]["user_plane"]["verified"] is True, "success user plane not verified"
    )


def playbook_checks() -> None:
    text = (ROOT / "deployment/playbooks/verify_live_testbed.yml").read_text(
        encoding="utf-8"
    )
    for marker in (
        "--evidence",
        "/tmp/synthran-software-ue-acceptance-failure.json",
        "failed_when: false",
        "Retain structured software UE acceptance failure evidence",
        "software-ue-acceptance-failure.json",
        "Require the complete read-only software UE acceptance probe",
    ):
        require(marker in text, f"final acceptance lost diagnostic marker: {marker}")

    probe_pos = text.index(
        "Probe every selected software UE without changing testbed state"
    )
    evidence_pos = text.index(
        "Retain structured software UE acceptance failure evidence"
    )
    gate_pos = text.index("Require the complete read-only software UE acceptance probe")
    require(
        probe_pos < evidence_pos < gate_pos,
        "failure evidence is not retained before the fatal gate",
    )

    forbidden = (
        "kubectl delete",
        "helm uninstall",
        "helm upgrade",
        "pos allocations",
        "rhubarbe",
    )
    acceptance_section = text[probe_pos:gate_pos]
    for marker in forbidden:
        require(
            marker not in acceptance_section,
            f"read-only acceptance contains mutation marker: {marker}",
        )


def test_software_ue_diagnostics() -> None:
    stage_checks()
    playbook_checks()
    print("Software UE diagnostic acceptance checks passed")


UERANSIM_NODE = "imsi-001010000001121"


def ueransim_manifest() -> dict[str, Any]:
    document = manifest()
    document["deployment"]["ran"] = "ueransim"
    ue = document["deployment"]["ues"][0]
    ue["imsi"] = "001010000001121"
    ue["tunnel"] = {
        "namespace": "oai",
        "interface": "uesimtun0",
        "pod_labels": {
            "app": "ueransim",
            "component": "ue",
            "app.kubernetes.io/instance": "ueransim-uesim01",
        },
        "identity_cli": "/ueransim/nr-cli",
        "identity_node": UERANSIM_NODE,
    }
    return document


def ueransim_pod() -> dict[str, Any]:
    value = pod()
    value["metadata"] = {
        "name": "ueransim-uesim01-ue-7d9f",
        "labels": {
            "app": "ueransim",
            "component": "ue",
            "app.kubernetes.io/instance": "ueransim-uesim01",
        },
    }
    value["spec"] = {"containers": [{"name": "ue"}]}
    value["status"]["containerStatuses"][0]["name"] = "ue"
    return value


def nr_cli_report(
    *,
    node: str = UERANSIM_NODE,
    rm_state: str = "RM-REGISTERED",
    sessions: tuple[tuple[int, str, str, str], ...] = (
        (1, "PS-ACTIVE", "internet", "12.1.1.2"),
    ),
    tunnel_address: str = "12.1.1.2",
) -> str:
    lines = [
        f"### node {node}",
        "### status",
        "cm-state: CM-CONNECTED",
        f"rm-state: {rm_state}",
        "mm-state: MM-REGISTERED/NORMAL-SERVICE",
        "5u-state: 5U1-UPDATED",
        "sim-inserted: true",
        "selected-plmn: 001/01",
        "current-cell: 1",
        "current-plmn: 001/01",
        "current-tac: 1",
        "last-tai: PLMN[001/01] TAC[1]",
        "stored-suci: no-identity",
        "stored-guti:",
        " plmn: 001/01",
        " amf-region-id: 0x01",
        "has-emergency: false",
        "",
        "### ps-list",
    ]
    for psi, state, apn, address in sessions:
        lines += [
            f"PDU Session{psi}:",
            f" state: {state}",
            " session-type: IPv4",
            f" apn: {apn}",
            " s-nssai:",
            "  sst: 0x01",
            "  sd: 0xffffff",
            " emergency: false",
            f" address: {address}",
            " ambr: up[20Mb/s] down[40Mb/s]",
            " data-pending: false",
        ]
    lines += [
        "",
        "### addresses",
        "1: lo    inet 127.0.0.1/8 scope host lo\\       valid_lft forever",
        "3: eth0    inet 10.244.1.7/24 brd 10.244.1.255 scope global eth0\\       "
        "valid_lft forever",
        f"5: uesimtun0    inet {tunnel_address}/32 scope global uesimtun0\\       "
        "valid_lft forever",
    ]
    return "\n".join(lines) + "\n"


def ueransim_router(case: str) -> Callable[[list[str]], subprocess.CompletedProcess]:
    reports = {
        "identity-absent": nr_cli_report(node="imsi-001010000001122"),
        "identity-not-registered": nr_cli_report(rm_state="RM-DEREGISTERED"),
        "session-absent": nr_cli_report(sessions=()),
        "session-ambiguous": nr_cli_report(
            sessions=(
                (1, "PS-ACTIVE", "internet", "12.1.1.2"),
                (2, "PS-ACTIVE", "internet", "12.1.1.3"),
            )
        ),
        "session-mismatch": nr_cli_report(
            sessions=((1, "PS-ACTIVE", "streaming", "12.1.1.2"),)
        ),
        "identity-address-mismatch": nr_cli_report(
            sessions=((1, "PS-ACTIVE", "internet", "12.1.1.9"),)
        ),
    }

    def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
        command = list(argv)
        if command[:4] == ["kubectl", "get", "pods", "-n"]:
            return done(command, out=json.dumps({"items": [ueransim_pod()]}))
        if command[:2] == ["helm", "status"]:
            require(
                command[2] == "ueransim-uesim01", f"wrong release probed: {command}"
            )
            return done(command, out=json.dumps({"info": {"status": "deployed"}}))
        if command[:2] == ["kubectl", "exec"]:
            if command[-2:] == ["sh", "/ueransim/nr-cli"]:
                if case == "identity-query-failed":
                    return done(command, rc=127, err="nr-cli: not found")
                return done(command, out=reports.get(case, nr_cli_report()))
            if command[-4:] == ["ip", "-o", "link", "show"]:
                return done(
                    command,
                    out="1: lo: <LOOPBACK> mtu 65536\n5: uesimtun0: <POINTOPOINT,UP> mtu 1400\n",
                )
            if "addr" in command and "dev" in command:
                return done(
                    command,
                    out="5: uesimtun0    inet 12.1.1.2/32 scope global uesimtun0\n",
                )
            if "ping" in command:
                return done(command, out="1 packets transmitted, 1 received")
            if command[-5:-1] == ["ip", "-4", "-o", "addr"]:
                return done(command, out="")
        if command[:2] == ["kubectl", "logs"]:
            return done(command, out="normal UE log line\n")
        raise CheckError(f"unhandled command for {case}: {command}")

    return run


def test_ueransim_node_identity_diagnostics() -> None:
    probe = load_probe()
    for case in (
        "identity-query-failed",
        "identity-absent",
        "identity-not-registered",
        "session-absent",
        "session-ambiguous",
        "session-mismatch",
        "identity-address-mismatch",
    ):
        probe._run = ueransim_router(case)
        with tempfile.TemporaryDirectory(prefix="synthran-ueransim-identity-") as value:
            evidence = Path(value) / "failure.json"
            try:
                probe.probe_selected_bindings(
                    ueransim_manifest(), evidence_path=str(evidence)
                )
            except probe.ProbeFailure as exc:
                require(exc.stage == case, f"{case}: got stage {exc.stage!r}")
            else:
                raise CheckError(f"{case}: probe unexpectedly succeeded")
            document = json.loads(evidence.read_text(encoding="utf-8"))
            require(document["stage"] == case, f"{case}: evidence stage mismatch")

    probe._run = ueransim_router("success")
    bindings = probe.probe_selected_bindings(ueransim_manifest())
    require(len(bindings) == 1, "UERANSIM success case did not return one binding")
    require(
        bindings[0]["identity"]
        == {
            "method": "nr-cli",
            "node": UERANSIM_NODE,
            "rm_state": "RM-REGISTERED",
            "cm_state": "CM-CONNECTED",
            "pdu_session": 1,
            "dnn": "internet",
            "address": "12.1.1.2",
            "interface": "uesimtun0",
        },
        f"unexpected identity proof: {bindings[0].get('identity')}",
    )


def test_nr_cli_report_parser_reads_every_node_in_one_pod() -> None:
    probe = load_probe()
    first = nr_cli_report()
    second = nr_cli_report(
        node="imsi-001010000001122",
        sessions=((1, "PS-ACTIVE", "internet", "12.1.1.3"),),
        tunnel_address="12.1.1.3",
    )
    text = first.split("### addresses")[0] + second
    report = probe._parse_nr_cli_report(
        text.replace("uesimtun0    inet 12.1.1.3", "uesimtun1    inet 12.1.1.3")
    )
    require(
        sorted(report["nodes"]) == [UERANSIM_NODE, "imsi-001010000001122"],
        f"parser lost a node: {sorted(report['nodes'])}",
    )
    require(
        report["nodes"][UERANSIM_NODE]["sessions"][1]["address"] == "12.1.1.2",
        "parser misread the first node's PDU address",
    )
    require(
        report["nodes"][UERANSIM_NODE]["status"]["rm-state"] == "RM-REGISTERED",
        "parser misread the registration state",
    )
    require(
        ("uesimtun1", "12.1.1.3") in report["addresses"],
        f"parser misread pod addresses: {report['addresses']}",
    )


GROUP = (
    ("uesim01", "001010000001121", "12.1.1.12", "uesimtun2"),
    ("uesim02", "001010000001122", "12.1.1.10", "uesimtun0"),
    ("uesim03", "001010000001123", "12.1.1.11", "uesimtun1"),
)


def group_manifest() -> dict[str, Any]:
    document = ueransim_manifest()
    template = document["deployment"]["ues"][0]
    document["deployment"]["ues"] = []
    for member, (device, imsi, _, _) in enumerate(GROUP):
        ue = copy.deepcopy(template)
        ue["device"] = device
        ue["index"] = member + 1
        ue["imsi"] = imsi
        tunnel = ue["tunnel"]
        tunnel.pop("interface")
        tunnel["interface_pattern"] = "uesimtun{n}"
        tunnel["identity_node"] = f"imsi-{imsi}"
        tunnel["ue_group"] = {
            "release": "ueransim-uesim01",
            "leader": "uesim01",
            "member": member,
            "size": len(GROUP),
        }
        document["deployment"]["ues"].append(ue)
    return document


def group_report() -> str:
    sections = []
    for _, imsi, address, _ in GROUP:
        node = nr_cli_report(
            node=f"imsi-{imsi}",
            sessions=((1, "PS-ACTIVE", "internet", address),),
        )
        sections.append(node.split("### addresses")[0])
    addresses = ["### addresses", "1: lo    inet 127.0.0.1/8 scope host lo"]
    for index, (_, _, address, interface) in enumerate(GROUP):
        addresses.append(
            f"{index + 5}: {interface}    inet {address}/32 scope global {interface}"
        )
    return "".join(sections) + "\n".join(addresses) + "\n"


def test_one_report_binds_every_group_member_to_its_own_tunnel() -> None:
    probe = load_probe()
    reports: list[list[str]] = []
    base = ueransim_router("success")

    def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
        command = list(argv)
        if command[:2] == ["kubectl", "exec"] and command[-2:] == [
            "sh",
            "/ueransim/nr-cli",
        ]:
            reports.append(command)
            return done(command, out=group_report())
        return base(command)

    probe._run = run
    bindings = probe.probe_selected_bindings(group_manifest())
    require(len(reports) == 1, f"expected one nr-cli exec per pod, got {len(reports)}")
    observed = {
        binding["device"]: (binding["interface"], binding["address"])
        for binding in bindings
    }
    expected = {device: (interface, address) for device, _, address, interface in GROUP}
    require(observed == expected, f"group members bound wrongly: {observed}")
    for binding in bindings:
        require(
            binding["identity"]["interface"] == binding["interface"],
            f"{binding['device']} identity proof names another tunnel",
        )
        require(
            binding["user_plane"]["source_interface"] == binding["interface"],
            f"{binding['device']} probed the user plane from another tunnel",
        )


def test_group_member_without_a_numbered_tunnel_is_rejected() -> None:
    probe = load_probe()
    base = ueransim_router("success")

    def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
        command = list(argv)
        if command[:2] == ["kubectl", "exec"] and command[-2:] == [
            "sh",
            "/ueransim/nr-cli",
        ]:
            return done(command, out=group_report().replace("uesimtun1 ", "eth1 ", 1))
        return base(command)

    probe._run = run
    try:
        probe.probe_selected_bindings(group_manifest())
    except probe.ProbeFailure as exc:
        require(exc.stage == "tunnel-pattern-mismatch", f"got stage {exc.stage!r}")
        require(exc.device == "uesim03", f"wrong member rejected: {exc.device}")
    else:
        raise CheckError("a member bound to a foreign interface was accepted")
