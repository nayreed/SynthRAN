#!/usr/bin/env python3
"""Contract checks for accepted-deployment Cellular Ambient-IoT Reader binding."""

from __future__ import annotations

import json
import tempfile
from copy import deepcopy
from pathlib import Path

import yaml

from synthran.ambient_iot.scenario import load_scenario
from synthran.execution.composition import write_resolved_readers


def expect_failure(action, fragment):
    try:
        action()
    except (ValueError, FileNotFoundError) as exc:
        assert fragment in str(exc), exc
    else:
        raise AssertionError(f"expected failure containing {fragment!r}")


def scientific(bindings=None):
    return {
        "model": {},
        "mqtt": {"qos": 1, "payload_bytes": 0, "topic_prefix": "synthran"},
        "devices": {"tag-001": {}, "tag-002": {}},
        "composition": {
            "schema_version": 1,
            "cellular_readers": {
                "bindings": bindings
                or {
                    "reader-0": {"ue": "uesim01"},
                    "reader-1": {"ue": "uesim02"},
                }
            },
        },
    }


def selected_testbed():
    return {
        "deployment": {
            "core": "oai",
            "ran": "oai",
            "platform": "rfsim",
            "nodes": {"core": "sopnode-f2", "ran": "sopnode-f3"},
            "network_profile": "default",
            "ues": ["uesim01", "uesim02"],
            "ue_slices": {"uesim01": "slice1", "uesim02": "slice2"},
            "reservation": {"mode": "disabled", "host_preparation": "preserve"},
        },
        "experiment": {},
    }


def ue(device, index, imsi, slice_name, dnn, interface, prefix):
    return {
        "device": device,
        "index": index,
        "imsi": imsi,
        "imsi_suffix": imsi[-10:],
        "slice": slice_name,
        "sst": "1",
        "sd": "EMPTY" if slice_name == "slice1" else "100000",
        "dnn": dnn,
        "address_cidr": "12.1.1.0/24" if slice_name == "slice1" else "14.1.1.0/24",
        "user_plane_target": "12.1.1.1",
        "tunnel": {
            "namespace": "oai",
            "interface": interface,
            "pod_name_prefix": prefix,
        },
    }


def write_yaml(path, value):
    path.write_text(yaml.safe_dump(value, sort_keys=False), encoding="utf-8")


def main():
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        loaded = scientific()

        run = root / "run"
        readers_dir = run / "model/ambient_iot"
        readers_dir.mkdir(parents=True)
        (readers_dir / "readers.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "readers": [
                        {
                            "reader_id": "reader-0",
                            "model_reader_id": 0,
                            "x": 0.0,
                            "y": 0.0,
                        },
                        {
                            "reader_id": "reader-1",
                            "model_reader_id": 1,
                            "x": 1.0,
                            "y": 0.0,
                        },
                    ],
                }
            ),
            encoding="utf-8",
        )
        (run / "model/source-manifest.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "reader_ues": {"reader-0": "uesim01", "reader-1": "uesim02"},
                }
            ),
            encoding="utf-8",
        )
        attachment = {
            "deployment_hash": "sha256:accepted-deployment",
            "deployment": {
                "ues": [
                    ue(
                        "uesim01",
                        1,
                        "001010000001121",
                        "slice1",
                        "internet",
                        "oaitun_ue1",
                        "oai-nr-ue-",
                    ),
                    ue(
                        "uesim02",
                        2,
                        "001010000001122",
                        "slice2",
                        "streaming",
                        "oaitun_ue1",
                        "oai-nr-ue2-",
                    ),
                ]
            },
        }
        resolved_path = write_resolved_readers(run, loaded, attachment)
        assert resolved_path == run / "resolved-cellular-readers.json"
        resolved = json.loads(resolved_path.read_text(encoding="utf-8"))
        assert resolved["deployment_hash"] == "sha256:accepted-deployment"
        assert resolved["composition_hash"].startswith("sha256:")
        by_reader = {item["reader_id"]: item for item in resolved["readers"]}
        assert by_reader["reader-0"]["cellular"]["ue"]["imsi"] == "001010000001121"
        assert (
            by_reader["reader-0"]["cellular"]["session"]["session_ref"]
            == "uesim01/primary"
        )
        assert by_reader["reader-0"]["cellular"]["session"]["pdu_session_id"] is None
        assert by_reader["reader-1"]["cellular"]["placement"]["namespace"] == "oai"
        assert (
            by_reader["reader-1"]["cellular"]["transport_contract"]["interface"]
            == "oaitun_ue1"
        )

        bad_manifest = deepcopy(
            json.loads((run / "model/source-manifest.json").read_text())
        )
        bad_manifest["reader_ues"]["reader-1"] = "uesim01"
        (run / "model/source-manifest.json").write_text(
            json.dumps(bad_manifest), encoding="utf-8"
        )
        expect_failure(
            lambda: write_resolved_readers(run, loaded, attachment),
            "differs from the prepared workload",
        )

    print("Accepted-deployment cellular reader binding contract OK")


if __name__ == "__main__":
    main()
