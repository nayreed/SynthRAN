#!/usr/bin/env python3
"""Prove selected software UE identity, tunnel and source-bound user plane.

The final accepted-testbed path is read-only.  Failures are classified by stage
and can be retained as bounded JSON evidence with --evidence.
"""

from __future__ import annotations

import argparse
import datetime as dt
import ipaddress
import json
import re
import subprocess
from pathlib import Path
from typing import Any


_SECRET_PATTERN = re.compile(
    r"(?i)\b(password|passwd|token|secret|fullkey|full_key|opc)\b\s*[:=]\s*([^\s,;]+)"
)
MAX_TEXT = 12000
LOG_TAIL_LINES = 120


class ProbeFailure(ValueError):
    def __init__(
        self,
        *,
        stage: str,
        device: str,
        detail: str,
        evidence: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.stage = stage
        self.device = device
        self.detail = detail
        self.evidence = evidence or {}


def _bounded(value: str, limit: int = MAX_TEXT) -> str:
    text = _SECRET_PATTERN.sub(lambda m: f"{m.group(1)}=<redacted>", value or "")
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n<truncated {len(text) - limit} chars>\n"


def _run(command: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, text=True, capture_output=True, check=False)


def _run_json(command: list[str], *, stage: str, device: str) -> dict[str, Any]:
    result = _run(command)
    if result.returncode:
        raise ProbeFailure(
            stage=stage,
            device=device,
            detail=_bounded(
                result.stderr or result.stdout or f"exit status {result.returncode}"
            ),
            evidence={
                "command": command,
                "returncode": result.returncode,
                "stdout": _bounded(result.stdout),
                "stderr": _bounded(result.stderr),
            },
        )
    try:
        value = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ProbeFailure(
            stage=stage,
            device=device,
            detail=f"command returned invalid JSON: {exc}",
            evidence={
                "command": command,
                "returncode": result.returncode,
                "stdout": _bounded(result.stdout),
                "stderr": _bounded(result.stderr),
            },
        ) from exc
    if not isinstance(value, dict):
        raise ProbeFailure(
            stage=stage,
            device=device,
            detail="command JSON result is not an object",
            evidence={"command": command, "stdout": _bounded(result.stdout)},
        )
    return value


def _ready(pod: dict[str, Any]) -> bool:
    for condition in pod.get("status", {}).get("conditions", []) or []:
        if condition.get("type") == "Ready":
            return str(condition.get("status", "")).lower() == "true"
    return False


def _pod_summary(pod: dict[str, Any]) -> dict[str, Any]:
    status = pod.get("status", {}) or {}
    spec = pod.get("spec", {}) or {}
    container_statuses = status.get("containerStatuses", []) or []
    return {
        "name": str((pod.get("metadata", {}) or {}).get("name", "")),
        "phase": str(status.get("phase", "")),
        "ready": _ready(pod),
        "containers": [
            str(item.get("name", "")) for item in spec.get("containers", []) or []
        ],
        "container_statuses": [
            {
                "name": str(item.get("name", "")),
                "ready": bool(item.get("ready", False)),
                "restart_count": int(item.get("restartCount", 0) or 0),
                "state": item.get("state", {}),
            }
            for item in container_statuses
        ],
    }


def _selector_matches_pod(pod: dict[str, Any], selector: dict[str, Any]) -> bool:
    metadata = pod.get("metadata", {}) or {}
    name = str(metadata.get("name", ""))
    prefix = selector.get("pod_name_prefix")
    if prefix and not name.startswith(str(prefix)):
        return False
    labels = metadata.get("labels", {}) or {}
    expected_labels = selector.get("pod_labels", {}) or {}
    return all(labels.get(key) == value for key, value in expected_labels.items())


def _release_name(deployment: dict[str, Any], ue: dict[str, Any]) -> str | None:
    ran = str(deployment.get("ran", "")).lower()
    if ran == "oai":
        prefix = str(ue.get("tunnel", {}).get("pod_name_prefix", ""))
        return prefix[:-1] if prefix.endswith("-") else prefix or None
    if ran == "srsran":
        return "srsran-ue"
    if ran == "ueransim":
        group = ue.get("tunnel", {}).get("ue_group") or {}
        if group.get("release"):
            return str(group["release"])
        return f"ueransim-{str(ue.get('device', '')).lower()}"
    return None


def _helm_snapshot(namespace: str, release: str | None) -> dict[str, Any]:
    if not release:
        return {"release": None, "checked": False}
    result = _run(
        ["helm", "status", release, "--namespace", namespace, "--output", "json"]
    )
    snapshot: dict[str, Any] = {
        "release": release,
        "checked": True,
        "returncode": result.returncode,
        "stdout": _bounded(result.stdout),
        "stderr": _bounded(result.stderr),
    }
    if result.returncode == 0:
        try:
            parsed = json.loads(result.stdout)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            snapshot["status"] = str(parsed.get("info", {}).get("status", ""))
    return snapshot


def _pod_runtime_evidence(namespace: str, pod: dict[str, Any]) -> dict[str, Any]:
    summary = _pod_summary(pod)
    name = summary["name"]
    details: dict[str, Any] = {"pod": summary, "containers": {}}
    for container in summary["containers"]:
        links = _run(
            [
                "kubectl",
                "exec",
                "-n",
                namespace,
                name,
                "-c",
                container,
                "--",
                "ip",
                "-o",
                "link",
                "show",
            ]
        )
        addresses = _run(
            [
                "kubectl",
                "exec",
                "-n",
                namespace,
                name,
                "-c",
                container,
                "--",
                "ip",
                "-4",
                "-o",
                "addr",
                "show",
            ]
        )
        logs = _run(
            [
                "kubectl",
                "logs",
                "-n",
                namespace,
                name,
                "-c",
                container,
                "--tail",
                str(LOG_TAIL_LINES),
            ]
        )
        details["containers"][container] = {
            "links": {
                "returncode": links.returncode,
                "stdout": _bounded(links.stdout),
                "stderr": _bounded(links.stderr),
            },
            "addresses": {
                "returncode": addresses.returncode,
                "stdout": _bounded(addresses.stdout),
                "stderr": _bounded(addresses.stderr),
            },
            "logs": {
                "returncode": logs.returncode,
                "stdout": _bounded(logs.stdout),
                "stderr": _bounded(logs.stderr),
            },
        }
    return details


def _failure_evidence(
    *,
    deployment: dict[str, Any],
    namespace: str,
    ue: dict[str, Any],
    pods: list[dict[str, Any]],
    failure: ProbeFailure,
) -> dict[str, Any]:
    selector = ue.get("tunnel", {}) or {}
    selected = [pod for pod in pods if _selector_matches_pod(pod, selector)]
    return {
        "schema_version": 1,
        "device": ue.get("device"),
        "stage": failure.stage,
        "detail": failure.detail,
        "selector": selector,
        "release": _helm_snapshot(namespace, _release_name(deployment, ue)),
        "matching_pods": [_pod_summary(pod) for pod in selected],
        "namespace_pods": [_pod_summary(pod) for pod in pods],
        "runtime": [_pod_runtime_evidence(namespace, pod) for pod in selected[:2]],
        "failure_context": failure.evidence,
        "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


def _write_failure(path: str | None, evidence: dict[str, Any]) -> None:
    if not path:
        return
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _read_remote_config(candidate: dict, path: str) -> str:
    result = _run(
        [
            "kubectl",
            "exec",
            "-n",
            candidate["namespace"],
            candidate["pod"],
            "-c",
            candidate["container"],
            "--",
            "cat",
            path,
        ]
    )
    if result.returncode:
        raise ValueError(
            f"cannot read {path} from {candidate['namespace']}/{candidate['pod']}: "
            f"{result.stderr.strip()}"
        )
    return result.stdout


def _check_config(ue: dict, candidate: dict) -> None:
    path = ue["tunnel"].get("identity_file")
    if not path:
        return
    content = _read_remote_config(candidate, path)
    checks = {
        "IMSI": rf"(?m)^\s*imsi\s*=\s*{re.escape(ue['imsi'])}\s*$",
        "DNN": rf"(?m)^\s*apn\s*=\s*{re.escape(ue['dnn'])}\s*$",
        "interface": rf"(?m)^\s*ip_devname\s*=\s*{re.escape(ue['tunnel']['interface'])}\s*$",
    }
    missing = [
        label for label, pattern in checks.items() if not re.search(pattern, content)
    ]
    if missing:
        raise ValueError(
            f"{ue['device']} tunnel exists in {candidate['pod']}, but {path} "
            f"does not match its expected {', '.join(missing)}"
        )


_NR_CLI_REPORT = (
    'cli="$1"; '
    'for node in $("$cli" --dump); do '
    'printf "### node %s\\n### status\\n" "$node"; '
    '"$cli" "$node" -e status; '
    'printf "\\n### ps-list\\n"; '
    '"$cli" "$node" -e ps-list; '
    'printf "\\n"; '
    "done; "
    'printf "### addresses\\n"; '
    "ip -4 -o addr show"
)


def _parse_nr_cli_report(text: str) -> dict[str, Any]:
    nodes: dict[str, dict[str, Any]] = {}
    addresses: list[tuple[str, str]] = []
    node: dict[str, Any] | None = None
    section = ""
    session: dict[str, str] | None = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("### node "):
            name = line[len("### node ") :].strip()
            node = nodes.setdefault(name, {"status": {}, "sessions": {}})
            section = ""
            continue
        if line in ("### status", "### ps-list"):
            section = line[4:]
            session = None
            continue
        if line == "### addresses":
            node = None
            section = "addresses"
            continue
        if not line.strip():
            continue
        if section == "addresses":
            match = re.match(r"^\d+:\s+(\S+)\s+inet\s+([0-9.]+)/", line)
            if match:
                addresses.append((match.group(1), match.group(2)))
            continue
        if node is None:
            continue
        if section == "status" and not line.startswith(" ") and ":" in line:
            key, _, value = line.partition(":")
            node["status"][key.strip()] = value.strip()
        elif section == "ps-list":
            if not line.startswith(" "):
                header = re.fullmatch(r"PDU Session(\d+):", line.strip())
                session = None
                if header:
                    session = node["sessions"].setdefault(int(header.group(1)), {})
            elif session is not None and not line.startswith("  ") and ":" in line:
                key, _, value = line.strip().partition(":")
                session[key.strip()] = value.strip()
    return {"nodes": nodes, "addresses": addresses}


def _nr_cli_report(candidate: dict, cli: str, device: str) -> dict[str, Any]:
    command = [
        "kubectl",
        "exec",
        "-n",
        candidate["namespace"],
        candidate["pod"],
        "-c",
        candidate["container"],
        "--",
        "sh",
        "-c",
        _NR_CLI_REPORT,
        "sh",
        cli,
    ]
    result = _run(command)
    if result.returncode:
        raise ProbeFailure(
            stage="identity-query-failed",
            device=device,
            detail=(
                f"cannot read UERANSIM node state with {cli} in "
                f"{candidate['pod']}/{candidate['container']}"
            ),
            evidence={
                "command": command[:9] + [cli],
                "returncode": result.returncode,
                "stdout": _bounded(result.stdout),
                "stderr": _bounded(result.stderr),
            },
        )
    report = _parse_nr_cli_report(result.stdout)
    report["output"] = _bounded(result.stdout)
    return report


def _interface_matches(pattern: str, interface: str) -> bool:
    prefix, marker, suffix = str(pattern).partition("{n}")
    if not marker:
        return False
    expression = re.escape(prefix) + "[0-9]+" + re.escape(suffix)
    return re.fullmatch(expression, interface) is not None


def _pod_report(
    candidate: dict[str, Any],
    cli: str,
    device: str,
    reports: dict[tuple[str, str, str], dict[str, Any]],
) -> dict[str, Any]:
    key = (candidate["namespace"], candidate["pod"], candidate["container"])
    if key not in reports:
        reports[key] = _nr_cli_report(candidate, cli, device)
    return reports[key]


def _registered_session(
    ue: dict[str, Any], report: dict[str, Any], pod: str
) -> tuple[dict[str, Any], int, dict[str, str]]:
    device = str(ue["device"])
    node_name = str(ue["tunnel"]["identity_node"])
    evidence = {"node": node_name, "report": report["output"]}
    node = report["nodes"].get(node_name)
    if node is None:
        raise ProbeFailure(
            stage="identity-absent",
            device=device,
            detail=f"UERANSIM node {node_name} is not running in {pod}",
            evidence={**evidence, "nodes": sorted(report["nodes"])},
        )
    rm_state = node["status"].get("rm-state")
    if rm_state != "RM-REGISTERED":
        raise ProbeFailure(
            stage="identity-not-registered",
            device=device,
            detail=f"UERANSIM node {node_name} is {rm_state or 'in an unknown state'}",
            evidence={**evidence, "status": node["status"]},
        )
    active = {
        psi: session
        for psi, session in node["sessions"].items()
        if session.get("state") == "PS-ACTIVE"
    }
    if len(active) != 1:
        raise ProbeFailure(
            stage="session-absent" if not active else "session-ambiguous",
            device=device,
            detail=(
                f"UERANSIM node {node_name} has {len(active)} active PDU sessions, "
                "expected exactly one"
            ),
            evidence={**evidence, "sessions": node["sessions"]},
        )
    psi, session = next(iter(active.items()))
    if session.get("apn") != str(ue["dnn"]):
        raise ProbeFailure(
            stage="session-mismatch",
            device=device,
            detail=(
                f"UERANSIM node {node_name} PDU session {psi} uses DNN "
                f"{session.get('apn')!r}, expected {ue['dnn']!r}"
            ),
            evidence={**evidence, "session": session},
        )
    return node, psi, session


def _candidate_from_identity(
    namespace: str,
    pod: dict[str, Any],
    summary: dict[str, Any],
    ue: dict[str, Any],
    reports: dict[tuple[str, str, str], dict[str, Any]],
) -> dict[str, Any]:
    device = str(ue["device"])
    selector = ue["tunnel"]
    if len(summary["containers"]) != 1:
        raise ProbeFailure(
            stage="container-ambiguous",
            device=device,
            detail=(
                f"pod {summary['name']} has {len(summary['containers'])} containers, "
                "expected one UERANSIM container"
            ),
            evidence={"pod": summary},
        )
    base = {
        "namespace": namespace,
        "pod": summary["name"],
        "container": summary["containers"][0],
    }
    report = _pod_report(base, str(selector["identity_cli"]), device, reports)
    _, _, session = _registered_session(ue, report, summary["name"])
    address = session.get("address")
    holders = [name for name, value in report["addresses"] if value == address]
    evidence = {"session": session, "addresses": report["addresses"]}
    if len(holders) != 1:
        raise ProbeFailure(
            stage="tunnel-absent" if not holders else "tunnel-ambiguous",
            device=device,
            detail=(
                f"PDU address {address} of {selector['identity_node']} is held by "
                f"{len(holders)} interfaces in {summary['name']}, expected one"
            ),
            evidence=evidence,
        )
    pattern = str(selector.get("interface_pattern", ""))
    if not _interface_matches(pattern, holders[0]):
        raise ProbeFailure(
            stage="tunnel-pattern-mismatch",
            device=device,
            detail=f"interface {holders[0]!r} does not match {pattern!r}",
            evidence=evidence,
        )
    return {
        **base,
        "interface": holders[0],
        "address": address,
        "pod_uid": (pod.get("metadata", {}) or {}).get("uid"),
        "pod_labels": (pod.get("metadata", {}) or {}).get("labels", {}) or {},
    }


def _verify_nr_cli_identity(
    ue: dict[str, Any],
    candidate: dict[str, Any],
    reports: dict[tuple[str, str, str], dict[str, Any]],
) -> dict[str, Any] | None:
    tunnel = ue["tunnel"]
    cli = tunnel.get("identity_cli")
    if not cli:
        return None
    device = str(ue["device"])
    node_name = str(tunnel["identity_node"])
    report = _pod_report(candidate, str(cli), device, reports)
    node, psi, session = _registered_session(ue, report, candidate["pod"])
    evidence = {"node": node_name, "report": report["output"]}
    address = session.get("address")
    holders = [name for name, value in report["addresses"] if value == address]
    if address != candidate["address"] or holders != [candidate["interface"]]:
        raise ProbeFailure(
            stage="identity-address-mismatch",
            device=device,
            detail=(
                f"UERANSIM node {node_name} PDU address {address} is not the "
                f"{candidate['interface']} address {candidate['address']}"
            ),
            evidence={
                **evidence,
                "session": session,
                "address_holders": holders,
            },
        )
    return {
        "method": "nr-cli",
        "node": node_name,
        "rm_state": node["status"].get("rm-state"),
        "cm_state": node["status"].get("cm-state"),
        "pdu_session": psi,
        "dnn": session.get("apn"),
        "address": address,
        "interface": candidate["interface"],
    }


def _verify_oai_upf_probe(namespace: str, probe: dict, device: str) -> dict:
    target = str(probe.get("address", ""))
    interface = str(probe.get("interface", "tun0"))
    pods = _run_json(
        [
            "kubectl",
            "get",
            "pods",
            "-n",
            namespace,
            "-l",
            "app.kubernetes.io/name=oai-upf",
            "-o",
            "json",
        ],
        stage="user-plane-target-absent",
        device=device,
    ).get("items", [])
    if len(pods) != 1:
        raise ProbeFailure(
            stage="user-plane-target-ambiguous",
            device=device,
            detail=f"expected exactly one OAI UPF pod, found {len(pods)}",
            evidence={"matching_pods": [_pod_summary(pod) for pod in pods]},
        )
    pod = pods[0]
    summary = _pod_summary(pod)
    if summary["phase"] != "Running" or not summary["ready"]:
        raise ProbeFailure(
            stage="user-plane-target-not-ready",
            device=device,
            detail=f"OAI UPF pod {summary['name']} is not Running/Ready",
            evidence={"pod": summary},
        )
    container = (
        "upf"
        if "upf" in summary["containers"]
        else (summary["containers"][0] if summary["containers"] else "")
    )
    if not container:
        raise ProbeFailure(
            stage="user-plane-target-absent",
            device=device,
            detail=f"OAI UPF pod {summary['name']} has no executable container",
            evidence={"pod": summary},
        )
    address_result = _run(
        [
            "kubectl",
            "exec",
            "-n",
            namespace,
            summary["name"],
            "-c",
            container,
            "--",
            "ip",
            "-4",
            "-o",
            "addr",
            "show",
            "dev",
            interface,
        ]
    )
    addresses = re.findall(r"\binet\s+([0-9.]+)/", address_result.stdout)
    if address_result.returncode or target not in addresses:
        raise ProbeFailure(
            stage="user-plane-target-mismatch",
            device=device,
            detail=(
                f"sealed OAI UPF endpoint {target} is not owned by "
                f"{summary['name']}:{interface}"
            ),
            evidence={
                "pod": summary,
                "interface": interface,
                "returncode": address_result.returncode,
                "stdout": _bounded(address_result.stdout),
                "stderr": _bounded(address_result.stderr),
                "addresses": addresses,
            },
        )
    return {
        "pod": summary["name"],
        "container": container,
        "interface": interface,
        "address": target,
    }


def _probe_user_plane(candidate: dict, ue: dict) -> dict:
    probe = ue.get("user_plane_probe")
    if not isinstance(probe, dict) or not probe.get("kind"):
        raise ValueError(
            f"deployment contract for {ue['device']} has no user-plane probe"
        )
    target = str(probe.get("address", ""))
    try:
        ipaddress.ip_address(target)
    except ValueError as exc:
        raise ValueError(
            f"invalid user-plane target in deployment contract for {ue['device']}: {target!r}"
        ) from exc
    target_kind = str(probe["kind"])
    target_interface = probe.get("interface")
    target_runtime = None
    if target_kind == "oai-upf-tun0":
        target_runtime = _verify_oai_upf_probe(
            candidate["namespace"],
            probe,
            str(ue["device"]),
        )
    command = [
        "kubectl",
        "exec",
        "-n",
        candidate["namespace"],
        candidate["pod"],
        "-c",
        candidate["container"],
        "--",
        "ping",
        "-I",
        candidate["interface"],
        "-c",
        "1",
        "-W",
        "3",
        target,
    ]
    result = _run(command)
    if result.returncode:
        detail = (result.stderr or result.stdout).strip()
        raise ValueError(
            f"{ue['device']} cannot reach selected user-plane endpoint {target} from "
            f"{candidate['interface']}: {detail}"
        )
    return {
        "verified": True,
        "method": "icmp_echo",
        "source_interface": candidate["interface"],
        "source_address": candidate["address"],
        "target_address": target,
        "target_kind": target_kind,
        "target_interface": target_interface,
        "target_runtime": target_runtime,
        "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


def _validate_candidate(
    ue: dict[str, Any],
    candidate: dict[str, Any],
    used: set[tuple[str, str, str]],
    reports: dict[tuple[str, str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    identity = (candidate["namespace"], candidate["pod"], candidate["interface"])
    if identity in used:
        raise ValueError(
            f"multiple devices resolve to the same live tunnel: {identity}"
        )
    try:
        network = ipaddress.ip_network(ue["address_cidr"], strict=False)
        address = ipaddress.ip_address(candidate["address"])
    except ValueError as exc:
        raise ValueError(
            f"invalid tunnel address contract for {ue['device']}: {exc}"
        ) from exc
    if address not in network:
        raise ValueError(
            f"{ue['device']} has {address} on {candidate['interface']}, "
            f"outside its expected slice network {network}"
        )
    _check_config(ue, candidate)
    ue_identity = _verify_nr_cli_identity(
        ue, candidate, reports if reports is not None else {}
    )
    user_plane = _probe_user_plane(candidate, ue)
    used.add(identity)
    binding = {
        "device": ue["device"],
        "index": ue["index"],
        "imsi": ue["imsi"],
        "slice": ue["slice"],
        "sst": str(ue["sst"]),
        "sd": str(ue["sd"]),
        "dnn": ue["dnn"],
        "namespace": candidate["namespace"],
        "pod": candidate["pod"],
        "pod_uid": candidate.get("pod_uid"),
        "pod_labels": candidate.get("pod_labels", {}),
        "container": candidate["container"],
        "interface": candidate["interface"],
        "address": candidate["address"],
        "software_verified": True,
        "user_plane": user_plane,
    }
    if ue_identity is not None:
        binding["identity"] = ue_identity
    return binding


def _select_expected(
    manifest: dict[str, Any], device: str | None
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    deployment = manifest.get("deployment", {})
    if deployment.get("platform") != "rfsim":
        raise ProbeFailure(
            stage="contract",
            device=device or "<all>",
            detail="software UE validation requires an rfsim deployment",
        )
    expected = deployment.get("ues", [])
    if not expected:
        raise ProbeFailure(
            stage="contract",
            device=device or "<all>",
            detail="deployment identity contains no UEs",
        )
    if device is not None:
        expected = [ue for ue in expected if str(ue.get("device")) == device]
        if len(expected) != 1:
            raise ProbeFailure(
                stage="contract",
                device=device,
                detail=f"deployment identity must contain exactly one selected UE named {device!r}",
            )
    return deployment, expected


def _candidate_from_runtime(
    *,
    deployment: dict[str, Any],
    namespace: str,
    ue: dict[str, Any],
    pods: list[dict[str, Any]],
    reports: dict[tuple[str, str, str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    device = str(ue["device"])
    selector = ue["tunnel"]
    release = _release_name(deployment, ue)
    helm = _helm_snapshot(namespace, release)
    if helm.get("checked") and helm.get("returncode") != 0:
        raise ProbeFailure(
            stage="helm-release-absent",
            device=device,
            detail=f"expected Helm release {release!r} is not readable in namespace {namespace}",
            evidence={"release": helm},
        )
    if helm.get("checked") and helm.get("status") != "deployed":
        raise ProbeFailure(
            stage="helm-release-not-deployed",
            device=device,
            detail=f"Helm release {release!r} status is {helm.get('status')!r}, expected 'deployed'",
            evidence={"release": helm},
        )

    matching = [pod for pod in pods if _selector_matches_pod(pod, selector)]
    if not matching:
        raise ProbeFailure(
            stage="pod-absent",
            device=device,
            detail=f"no pod matches selector {selector}",
        )
    if len(matching) != 1:
        raise ProbeFailure(
            stage="pod-ambiguous",
            device=device,
            detail=f"{len(matching)} pods match selector {selector}",
            evidence={"matching_pods": [_pod_summary(pod) for pod in matching]},
        )

    pod = matching[0]
    summary = _pod_summary(pod)
    if summary["phase"] != "Running":
        raise ProbeFailure(
            stage="pod-not-running",
            device=device,
            detail=f"pod {summary['name']} phase is {summary['phase']!r}",
            evidence={"pod": summary},
        )
    if not summary["ready"]:
        raise ProbeFailure(
            stage="pod-not-ready",
            device=device,
            detail=f"pod {summary['name']} is Running but Ready is false",
            evidence={"pod": summary},
        )
    if not summary["containers"]:
        raise ProbeFailure(
            stage="container-absent",
            device=device,
            detail=f"pod {summary['name']} contains no containers",
            evidence={"pod": summary},
        )
    if selector.get("interface") is None and selector.get("identity_cli"):
        return _candidate_from_identity(
            namespace, pod, summary, ue, reports if reports is not None else {}
        )

    interface = str(selector["interface"])
    successful_exec = 0
    interface_matches: list[tuple[str, subprocess.CompletedProcess[str]]] = []
    exec_errors: dict[str, Any] = {}
    observed_links: dict[str, str] = {}
    for container in summary["containers"]:
        result = _run(
            [
                "kubectl",
                "exec",
                "-n",
                namespace,
                summary["name"],
                "-c",
                container,
                "--",
                "ip",
                "-o",
                "link",
                "show",
            ]
        )
        if result.returncode == 0:
            successful_exec += 1
            observed_links[container] = _bounded(result.stdout)
            interfaces = []
            for line in result.stdout.splitlines():
                parts = line.split(":", 2)
                if len(parts) >= 2:
                    interfaces.append(parts[1].strip().split("@", 1)[0])
            if interface in interfaces:
                interface_matches.append((container, result))
        else:
            exec_errors[container] = {
                "returncode": result.returncode,
                "stdout": _bounded(result.stdout),
                "stderr": _bounded(result.stderr),
            }

    if not interface_matches:
        stage = "exec-failed" if successful_exec == 0 else "tunnel-absent"
        detail = (
            f"cannot execute interface probe in any container of pod {summary['name']}"
            if stage == "exec-failed"
            else f"expected interface {interface!r} is absent from pod {summary['name']}"
        )
        raise ProbeFailure(
            stage=stage,
            device=device,
            detail=detail,
            evidence={
                "pod": summary,
                "exec_errors": exec_errors,
                "observed_links": observed_links,
            },
        )
    if len(interface_matches) != 1:
        raise ProbeFailure(
            stage="tunnel-ambiguous",
            device=device,
            detail=f"interface {interface!r} exists in {len(interface_matches)} containers",
            evidence={"containers": [name for name, _ in interface_matches]},
        )

    container = interface_matches[0][0]
    address_result = _run(
        [
            "kubectl",
            "exec",
            "-n",
            namespace,
            summary["name"],
            "-c",
            container,
            "--",
            "ip",
            "-4",
            "-o",
            "addr",
            "show",
            "dev",
            interface,
        ]
    )
    if address_result.returncode:
        raise ProbeFailure(
            stage="address-query-failed",
            device=device,
            detail=f"cannot query IPv4 address for {interface!r} in {summary['name']}/{container}",
            evidence={
                "returncode": address_result.returncode,
                "stdout": _bounded(address_result.stdout),
                "stderr": _bounded(address_result.stderr),
            },
        )
    addresses = re.findall(r"\binet\s+([0-9.]+)/", address_result.stdout)
    if not addresses:
        raise ProbeFailure(
            stage="tunnel-no-ipv4",
            device=device,
            detail=f"interface {interface!r} has no IPv4 address",
            evidence={"address_output": _bounded(address_result.stdout)},
        )
    if len(addresses) != 1:
        raise ProbeFailure(
            stage="tunnel-multiple-ipv4",
            device=device,
            detail=f"interface {interface!r} has {len(addresses)} IPv4 addresses, expected exactly one",
            evidence={"addresses": addresses},
        )

    return {
        "namespace": namespace,
        "pod": summary["name"],
        "container": container,
        "interface": interface,
        "address": addresses[0],
        "pod_uid": (pod.get("metadata", {}) or {}).get("uid"),
        "pod_labels": (pod.get("metadata", {}) or {}).get("labels", {}) or {},
    }


def probe_selected_bindings(
    manifest: dict[str, Any],
    *,
    device: str | None = None,
    evidence_path: str | None = None,
) -> list[dict[str, Any]]:
    deployment, expected = _select_expected(manifest, device)
    namespace = str(manifest["deployment"]["topology"]["namespace"])
    pods_doc = _run_json(
        ["kubectl", "get", "pods", "-n", namespace, "-o", "json"],
        stage="pod-list-failed",
        device=device or "<all>",
    )
    pods = pods_doc.get("items", [])
    if not isinstance(pods, list):
        raise ProbeFailure(
            stage="pod-list-failed",
            device=device or "<all>",
            detail="kubectl pod list JSON does not contain an items list",
        )

    bindings: list[dict[str, Any]] = []
    used: set[tuple[str, str, str]] = set()
    reports: dict[tuple[str, str, str], dict[str, Any]] = {}
    for ue in expected:
        try:
            candidate = _candidate_from_runtime(
                deployment=deployment,
                namespace=namespace,
                ue=ue,
                pods=pods,
                reports=reports,
            )
            try:
                binding = _validate_candidate(ue, candidate, used, reports)
            except ProbeFailure:
                raise
            except ValueError as exc:
                detail = str(exc)
                if "outside its expected slice network" in detail:
                    stage = "slice-address-mismatch"
                elif "does not match its expected" in detail or "cannot read" in detail:
                    stage = "identity-mismatch"
                elif (
                    "cannot reach selected UPF" in detail
                    or "cannot reach selected user-plane endpoint" in detail
                ):
                    stage = "user-plane-failed"
                else:
                    stage = "binding-validation-failed"
                raise ProbeFailure(
                    stage=stage,
                    device=str(ue["device"]),
                    detail=detail,
                ) from exc
            bindings.append(binding)
        except ProbeFailure as failure:
            evidence = _failure_evidence(
                deployment=deployment,
                namespace=namespace,
                ue=ue,
                pods=pods,
                failure=failure,
            )
            _write_failure(evidence_path, evidence)
            raise ProbeFailure(
                stage=failure.stage,
                device=failure.device,
                detail=failure.detail,
                evidence=evidence,
            ) from failure
    return bindings


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expected", required=True)
    parser.add_argument(
        "--device",
        help="validate only one selected logical UE while preserving the full deployment identity",
    )
    parser.add_argument(
        "--evidence",
        help="write bounded structured failure evidence to this path before exiting nonzero",
    )
    args = parser.parse_args(argv)
    manifest = json.loads(Path(args.expected).read_text(encoding="utf-8"))
    try:
        bindings = probe_selected_bindings(
            manifest,
            device=args.device,
            evidence_path=args.evidence,
        )
    except (
        KeyError,
        ProbeFailure,
        subprocess.CalledProcessError,
        json.JSONDecodeError,
    ) as exc:
        if isinstance(exc, ProbeFailure):
            raise SystemExit(
                f"live software UE acceptance check failed at stage={exc.stage} "
                f"device={exc.device}: {exc.detail}"
                + (f"; evidence={args.evidence}" if args.evidence else "")
            ) from exc
        raise SystemExit(f"live software UE acceptance check failed: {exc}") from exc
    print(json.dumps(bindings, sort_keys=True))


if __name__ == "__main__":
    main()
