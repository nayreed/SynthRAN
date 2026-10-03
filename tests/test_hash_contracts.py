"""Byte and digest goldens for every sealed hash contract outside the model."""

from __future__ import annotations

import copy
import hashlib
import json
import math
import re
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from synthran.testbed import acceptance
from synthran.results import archive
from synthran.testbed import identity as deployment_identity, state as deployment_state
from synthran.qualification.evidence import physical as physical_evidence
from synthran.testbed.support import provenance
from synthran.composition.readers import resolve_cellular_readers
from synthran.execution.authority import check_hash
from synthran.execution.path import build_reader_path_plan
from synthran.workload import bundle
from tests.fixtures.reader_path import executions, service

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = ROOT / "tests/fixtures/goldens/hash-contracts.json"

SAMPLE = {
    "zeta": [3, 2.5, -0.0, 1e100, True, False, None],
    "alpha": {"nested": "value", "ünïcode": "naïve €"},
    "beta": 'line\nbreak\t"quoted"',
    "count": 12345678901234567890,
}
NON_FINITE = {"nan": math.nan, "inf": math.inf, "ninf": -math.inf}


def _outcome(function, *args, **kwargs):
    try:
        value = function(*args, **kwargs)
    except Exception as error:
        # Python 3.12 appended the rejected value to this standard-library message.
        message = re.sub(r"(not JSON compliant): .*$", r"\1", str(error))
        return {"raises": type(error).__name__, "message": message}
    if isinstance(value, bytes):
        return {"bytes": value.decode("utf-8")}
    return {"value": value}


def _canonical_contracts() -> dict:
    return {
        "deployment_state._canonical": _outcome(deployment_state._canonical, SAMPLE),
        "deployment_state.content_hash": _outcome(
            deployment_state.content_hash, SAMPLE
        ),
        "deployment_state.content_hash.reordered": _outcome(
            deployment_state.content_hash, dict(reversed(list(SAMPLE.items())))
        ),
        "deployment_state.content_hash.non_finite": _outcome(
            deployment_state.content_hash, NON_FINITE
        ),
        "deployment_state._canonical.non_finite": _outcome(
            deployment_state._canonical, NON_FINITE
        ),
        "deployment_state.content_hash.unserializable": _outcome(
            deployment_state.content_hash, {"set": {1}}
        ),
        "archive._canonical": _outcome(archive._canonical, SAMPLE),
        "archive._canonical.non_finite": _outcome(archive._canonical, NON_FINITE),
        "bundle.canonical": _outcome(bundle.canonical, SAMPLE),
        "bundle.canonical.non_finite": _outcome(bundle.canonical, NON_FINITE),
    }


def _file_contracts(root: Path) -> dict:
    empty = root / "empty.bin"
    empty.write_bytes(b"")
    text = root / "text.txt"
    text.write_bytes("évidence\r\nline two\n".encode("utf-8"))
    large = root / "large.bin"
    large.write_bytes(bytes(range(256)) * 9000)
    missing = root / "missing.bin"
    functions = {
        "archive._sha256": archive._sha256,
        "acceptance._file_sha256": acceptance._file_sha256,
        "deployment_identity._sha256_file": deployment_identity._sha256_file,
        "provenance._sha256": provenance._sha256,
        "physical_evidence._sha256": physical_evidence._sha256,
        "bundle.digest": bundle.digest,
    }
    result = {}
    for label, function in functions.items():
        for path in (empty, text, large, missing):
            outcome = _outcome(function, path)
            if "message" in outcome:
                outcome["message"] = outcome["message"].replace(str(root), "<tmp>")
            result[f"{label}.{path.name}"] = outcome
    return result


def _network_profile() -> dict:
    return {
        "plmn": {"mcc": "001", "mnc": "01"},
        "slices": [
            {
                "name": "slice1",
                "sst": 1,
                "sd": "EMPTY",
                "dnn": "internet",
                "ip_prefix": "12.1.1",
            },
            {
                "name": "slice2",
                "sst": 1,
                "sd": "100000",
                "dnn": "streaming",
                "ip_prefix": "14.1.1",
            },
        ],
        "ues": {
            "uesim01": {"imsi_suffix": "0000000001", "slice": "slice1"},
            "uesim02": {"imsi_suffix": "0000000002", "slice": "slice2"},
            "qhat01": {
                "imsi_suffix": "0000000011",
                "slice": "slice1",
                "mode": "mbim",
                "interface": "wwan0",
            },
        },
    }


def _scenario(platform: str, ran: str, core: str, ues: list[str]) -> dict:
    deployment = {
        "core": core,
        "ran": ran,
        "platform": platform,
        "ues": ues,
        "nodes": {"core": "sopnode-f2", "ran": "sopnode-f3"},
        "network_profile": "fixture",
        "reservation": {
            "mode": "create",
            "host_preparation": "fresh",
            "image": "ubuntu-jammy",
        },
        "ansible_vars": {"example": "value"},
        "host_vars": {},
        "bridge_enabled": True,
    }
    if platform == "r2lab":
        deployment["ru"] = "n320"
    return {"deployment": deployment, "_source_directory": "/not/sealed"}


def _deployment_contracts() -> dict:
    profile = _network_profile()
    result = {}
    cases = {
        "rfsim-oai-oai": (
            _scenario("rfsim", "oai", "oai", ["uesim01", "uesim02"]),
            {
                "namespace": "oai",
                "transport": {
                    "user_plane_probe": {"kind": "oai-upf-tun0", "session_index": 0}
                },
            },
        ),
        "rfsim-srsran-open5gs": (
            _scenario("rfsim", "srsran", "open5gs", ["uesim01"]),
            None,
        ),
        "r2lab-oai-free5gc": (
            _scenario("r2lab", "oai", "free5gc", ["qhat01"]),
            {"namespace": "free5gc"},
        ),
    }
    for name, (scenario, topology) in cases.items():
        ue_map = deployment_state.build_ue_map(scenario, profile)
        resolved = deployment_state.resolve_user_plane_targets(
            scenario, profile, ue_map, topology or {}
        )
        manifest = deployment_state.build_manifest(
            scenario, profile, resolved, topology
        )
        result[f"build_manifest.{name}"] = {
            "scenario_hash": manifest["scenario_hash"],
            "deployment_hash": manifest["deployment_hash"],
            "document": deployment_state.content_hash(manifest),
        }
    identity = {
        "deployment": {"core": "oai"},
        "implementation": {"schema_version": 4},
    }
    result["acceptance.accepted_deployment_hash"] = acceptance.accepted_deployment_hash(
        identity
    )
    return result


def _execution_manifest(root: Path) -> dict:
    staged = root / "staged"
    for relative, content in {
        "ansible.cfg": "[defaults]\n",
        "playbooks/site.yml": "---\n- hosts: all\n",
        "group_vars/all/all.yml": "value: 1\n",
        "scripts/run_deployment.sh": "#!/usr/bin/env bash\n",
        "scripts/probe_software_ues.py": "print('probe')\n",
        "reference/EXECUTION_REFERENCE.json": '{"commit": "0"}\n',
        "roles/5g/oai/tasks/main.yml": "---\n",
        "roles/unselected/tasks/main.yml": "---\n",
    }.items():
        path = staged / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return deployment_identity.build_execution_manifest(
        {"core": "oai", "ran": "oai", "platform": "rfsim"}, staged
    )


def _composition_contracts() -> dict:
    readers = [
        {"reader_id": "reader-0", "position": [0, 0]},
        {"reader_id": "reader-1", "position": [5, 0]},
    ]
    ues = [
        {
            "device": "uesim01",
            "index": 1,
            "imsi": "001010000000001",
            "imsi_suffix": "0000000001",
            "slice": "slice1",
            "sst": "1",
            "sd": "EMPTY",
            "dnn": "internet",
            "address_cidr": "12.1.1.0/24",
            "user_plane_target": "12.1.1.1",
            "tunnel": {"namespace": "oai", "interface": "oaitun_ue1"},
        },
        {
            "device": "uesim02",
            "index": 2,
            "imsi": "001010000000002",
            "imsi_suffix": "0000000002",
            "slice": "slice2",
            "sst": "1",
            "sd": "100000",
            "dnn": "streaming",
            "address_cidr": "14.1.1.0/24",
            "user_plane_target": "14.1.1.1",
            "tunnel": {"namespace": "oai", "interface": "oaitun_ue1"},
        },
    ]
    composition = resolve_cellular_readers(
        readers,
        {"reader-0": {"ue": "uesim01"}, "reader-1": {"ue": "uesim02"}},
        ues,
        deployment_hash="sha256:deployment",
    )
    graph = executions()
    intent, sealed = service()
    plan = build_reader_path_plan(graph, sealed)
    tampered = copy.deepcopy(plan)
    tampered["service_id"] = "other"
    return {
        "composition_hash": composition["composition_hash"],
        "execution_hash": graph["execution_hash"],
        "intent_hash": intent["intent_hash"],
        "service_hash": sealed["service_hash"],
        "path_plan_hash": plan["path_plan_hash"],
        "path_ids": [path["path_id"] for path in plan["paths"]],
        "check_hash.valid": _outcome(check_hash, plan, "path_plan_hash"),
        "check_hash.tampered": _outcome(check_hash, tampered, "path_plan_hash"),
    }


def _workload_bundle(root: Path, schema_version: int) -> dict:
    directory = root / f"bundle-v{schema_version}"
    directory.mkdir()
    events = []
    for index, device in enumerate(("sensor-a", "sensor-b")):
        payload = json.dumps(
            {"event_id": f"e{index}", "device": device}, sort_keys=True
        )
        event = {
            "event_id": f"e{index}",
            "device": device,
            "topic": f"synthran/{device}",
            "payload": payload,
            "payload_sha256": hashlib.sha256(payload.encode()).hexdigest(),
            "time_offset_s": index * 0.5,
        }
        if schema_version == 2:
            event["reader_id"] = "reader-0"
            event["cellular"] = {"ue": "uesim01"}
        events.append(event)
    (directory / "events.jsonl").write_text(
        "".join(
            json.dumps(event, sort_keys=True, separators=(",", ":")) + "\n"
            for event in events
        ),
        encoding="utf-8",
    )
    (directory / "resolved-scenario.yml").write_text("mqtt: {}\n", encoding="utf-8")
    metadata = {
        "duration_seconds": 2.0,
        "event_count": 2,
        "seed": 1,
        "mqtt": {"qos": 1, "payload_bytes": 64, "topic_prefix": "synthran"},
    }
    if schema_version == 1:
        metadata["sensor_gateways"] = {"sensor-a": "sensor-a", "sensor-b": "sensor-b"}
    else:
        metadata.update(
            {
                "schema_version": 2,
                "composition_mode": "cellular_reader_v1",
                "reader_ues": {"reader-0": "uesim01"},
                "devices": ["sensor-a", "sensor-b"],
            }
        )
    manifest = bundle.write_manifest(directory, metadata)
    validated = bundle.validate_bundle(directory)
    return {
        "bundle_sha256": manifest["bundle_sha256"],
        "manifest_file_sha256": hashlib.sha256(
            (directory / bundle.MANIFEST).read_bytes()
        ).hexdigest(),
        "validated": validated == manifest,
    }


def _archive_manifest(root: Path) -> dict:
    evidence = root / "archive"
    (evidence / "nested").mkdir(parents=True)
    (evidence / "result.txt").write_text("scientific evidence\n", encoding="utf-8")
    (evidence / "nested/data.json").write_text('{"a": 1}\n', encoding="utf-8")
    calls = {}

    def put(_mc, local, remote, expected):
        calls[remote.rsplit("/", 1)[-1]] = expected

    with (
        mock.patch.object(archive, "_mc_binary", return_value="fake-mc"),
        mock.patch.object(archive, "_put_immutable", side_effect=put),
    ):
        result = archive.archive_directory(
            evidence,
            settings={
                "enabled": True,
                "backend": "s3",
                "alias": "alias",
                "bucket": "bucket",
                "prefix": "prefix",
                "remote_verify": True,
            },
            collection_id="collection",
            archive_kind="run",
            archive_id="run-1",
            phase="fixture",
            source_revision="0" * 40,
            remote_suffix="runs/run-1",
        )
    return {
        "manifest_sha256": result["manifest_sha256"],
        "manifest_file_sha256": hashlib.sha256(
            (evidence / "archive-manifest.json").read_bytes()
        ).hexdigest(),
        "uploaded": {
            name: digest
            for name, digest in sorted(calls.items())
            if name != "_ARCHIVED.json"
        },
    }


def observe() -> dict:
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        return {
            "canonical": _canonical_contracts(),
            "files": _file_contracts(root),
            "deployment": _deployment_contracts(),
            "execution_manifest": _execution_manifest(root),
            "composition": _composition_contracts(),
            "workload_bundle_v1": _workload_bundle(root, 1),
            "workload_bundle_v2": _workload_bundle(root, 2),
            "archive": _archive_manifest(root),
        }


class HashContractTests(unittest.TestCase):
    maxDiff = None

    def test_hash_contracts_match_goldens(self) -> None:
        expected = json.loads(GOLDEN.read_text(encoding="utf-8"))
        observed = json.loads(json.dumps(observe()))
        for section in expected:
            with self.subTest(section=section):
                self.assertEqual(observed.get(section), expected[section])
        self.assertEqual(set(observed), set(expected))


if __name__ == "__main__":
    unittest.main()
