"""Read-only UPF conntrack attestation for one exact MQTT socket tuple."""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import ipaddress
import json
import re
import subprocess
from typing import Any

_FIELDS = re.compile(r"\b(src|dst|sport|dport)=([^\s]+)")
_ORDER = ("src", "dst", "sport", "dport")


def _tuple(block: dict[str, str]) -> dict[str, list[Any]]:
    source = str(ipaddress.ip_address(block["src"]))
    destination = str(ipaddress.ip_address(block["dst"]))
    sport = int(block["sport"])
    dport = int(block["dport"])
    if not 1 <= sport <= 65535 or not 1 <= dport <= 65535:
        raise ValueError("conntrack tuple contains an invalid port")
    return {"source": [source, sport], "destination": [destination, dport]}


def parse_conntrack_line(line: str) -> dict[str, Any] | None:
    """Normalize the original and reply tuples from one TCP conntrack row."""

    prefix = line.split("src=", 1)[0].split()
    if "tcp" not in prefix:
        return None
    fields = _FIELDS.findall(line)
    if len(fields) < 8:
        return None
    first, second = fields[:4], fields[4:8]
    if tuple(key for key, _ in first) != _ORDER or tuple(key for key, _ in second) != _ORDER:
        return None
    try:
        original = _tuple(dict(first))
        reply = _tuple(dict(second))
    except (KeyError, TypeError, ValueError):
        return None
    return {"original": original, "reply": reply}


def matching_translations(lines, source, destination):
    matches = []
    for line in lines:
        parsed = parse_conntrack_line(line)
        if parsed and parsed["original"]["source"] == source and parsed["original"]["destination"] == destination:
            matches.append({**parsed, "line_sha256": hashlib.sha256(line.encode()).hexdigest()})
    return matches


def _run(argv):
    return subprocess.run(argv, text=True, capture_output=True, check=False)


def _upf_pods(core: str, document: dict[str, Any]) -> list[dict[str, Any]]:
    selected = []
    for pod in document.get("items", []):
        metadata = pod.get("metadata", {}) or {}
        labels = metadata.get("labels", {}) or {}
        name = str(metadata.get("name", ""))
        if str((pod.get("status", {}) or {}).get("phase", "")) != "Running":
            continue
        if core == "open5gs":
            match = str(labels.get("nf", "")).lower() == "upf"
        elif core == "free5gc":
            identity = " ".join([name, *[str(value) for value in labels.values()]]).lower()
            match = "upf" in identity
        else:
            match = False
        if match:
            selected.append(pod)
    return selected


def attest(core, namespace, path_id, source, destination, *, kubectl="kubectl"):
    """Find exactly one accepted-core conntrack entry for the selected flow."""

    if core not in {"open5gs", "free5gc"}:
        raise ValueError("conntrack translation attestation is only defined for declared NAT cores")
    source = [str(ipaddress.ip_address(source[0])), int(source[1])]
    destination = [str(ipaddress.ip_address(destination[0])), int(destination[1])]
    pods_result = _run([kubectl, "get", "pods", "-n", namespace, "-o", "json"])
    if pods_result.returncode:
        raise RuntimeError("cannot inspect core pods: " + (pods_result.stderr or pods_result.stdout).strip())
    document = json.loads(pods_result.stdout)
    pods = _upf_pods(core, document)
    if not pods:
        raise ValueError("no running selected-core UPF pod is visible")

    matches = []
    probe_errors = []
    for pod in pods:
        name = str((pod.get("metadata", {}) or {}).get("name", ""))
        # All regular containers in one pod share the same network namespace.
        # Probe until one container can expose that namespace's conntrack table,
        # then stop to avoid counting one flow once per sidecar.
        for container in (pod.get("spec", {}) or {}).get("containers", []) or []:
            cname = str(container.get("name", ""))
            result = _run([
                kubectl, "exec", "-n", namespace, name, "-c", cname, "--",
                "sh", "-c",
                "cat /proc/net/nf_conntrack 2>/dev/null || cat /proc/net/ip_conntrack 2>/dev/null",
            ])
            if result.returncode:
                probe_errors.append({"pod": name, "container": cname, "returncode": result.returncode})
                continue
            for match in matching_translations(result.stdout.splitlines(), source, destination):
                matches.append({"pod": name, "container": cname, **match})
            break

    if len(matches) != 1:
        detail = "none" if not matches else str(len(matches))
        raise ValueError(
            f"expected exactly one UPF conntrack translation for the selected socket, found {detail}; "
            f"probes_failed={len(probe_errors)}"
        )
    match = matches[0]
    return {
        "schema_version": 1,
        "kind": "netfilter_conntrack",
        "core": core,
        "namespace": namespace,
        "path_id": path_id,
        "pod": match["pod"],
        "container": match["container"],
        "original": match["original"],
        "reply": match["reply"],
        "line_sha256": match["line_sha256"],
        "observed_at": dt.datetime.now(dt.timezone.utc).isoformat(),
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--core", required=True, choices=("open5gs", "free5gc"))
    parser.add_argument("--namespace", required=True)
    parser.add_argument("--path-id", required=True)
    parser.add_argument("--source-address", required=True)
    parser.add_argument("--source-port", required=True, type=int)
    parser.add_argument("--destination-address", required=True)
    parser.add_argument("--destination-port", required=True, type=int)
    parser.add_argument("--kubectl", default="kubectl")
    args = parser.parse_args(argv)
    result = attest(
        args.core,
        args.namespace,
        args.path_id,
        [args.source_address, args.source_port],
        [args.destination_address, args.destination_port],
        kubectl=args.kubectl,
    )
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
