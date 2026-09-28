#!/usr/bin/env python3
"""Contract checks for accepted-deployment Cellular Ambient-IoT Reader binding."""

from __future__ import annotations

import json
import tempfile
from copy import deepcopy
from pathlib import Path

import yaml

from synthran.ambient_iot.scenario import load_scenario
from synthran.experiment_runtime.runner import (
    _configure_source,
    _validate_resolved_cellular_readers,
    _write_resolved_cellular_readers,
    configure,
)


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
        source = root / "science.yml"
        config = root / "selected.yml"
        write_yaml(source, scientific())
        write_yaml(config, selected_testbed())

        configured_source = _configure_source(source)
        assert configured_source["deployment"]["ues"] == ["uesim01", "uesim02"]
        assert all("gateway" not in item for item in configured_source["devices"].values())

        configure(config, source)
        loaded = load_scenario(config)
        assert all("gateway" not in item for item in loaded["devices"].values())
        assert loaded["composition"]["cellular_readers"]["bindings"]["reader-0"]["ue"] == "uesim01"

        invalid_source = root / "invalid-science.yml"
        invalid_config = root / "invalid-selected.yml"
        write_yaml(
            invalid_source,
            scientific({
                "reader-0": {"ue": "uesim01"},
                "reader-1": {"ue": "uesim03"},
            }),
        )
        write_yaml(invalid_config, selected_testbed())
        expect_failure(
            lambda: configure(invalid_config, invalid_source),
            "outside the selected deployment",
        )

        legacy_source = root / "legacy.yml"
        write_yaml(
            legacy_source,
            {
                "model": {},
                "mqtt": {},
                "devices": {"tag-001": {"gateway": "legacy-ue"}},
            },
        )
        legacy = _configure_source(legacy_source)
        assert legacy["devices"]["tag-001"]["gateway"] == "legacy-ue"
        assert legacy["deployment"]["ues"] == ["legacy-ue"]

        run = root / "run"
        readers_dir = run / "model/ambient_iot"
        readers_dir.mkdir(parents=True)
        (readers_dir / "readers.json").write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "readers": [
                        {"reader_id": "reader-0", "model_reader_id": 0, "x": 0.0, "y": 0.0},
                        {"reader_id": "reader-1", "model_reader_id": 1, "x": 1.0, "y": 0.0},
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
                    ue("uesim01", 1, "001010000001121", "slice1", "internet", "oaitun_ue1", "oai-nr-ue-"),
                    ue("uesim02", 2, "001010000001122", "slice2", "streaming", "oaitun_ue1", "oai-nr-ue2-"),
                ]
            },
        }
        resolved_path = _write_resolved_cellular_readers(run, loaded, attachment)
        assert resolved_path == run / "resolved-cellular-readers.json"
        resolved = json.loads(resolved_path.read_text(encoding="utf-8"))
        assert resolved["deployment_hash"] == "sha256:accepted-deployment"
        assert resolved["composition_hash"].startswith("sha256:")
        by_reader = {item["reader_id"]: item for item in resolved["readers"]}
        assert by_reader["reader-0"]["cellular"]["ue"]["imsi"] == "001010000001121"
        assert by_reader["reader-0"]["cellular"]["session"]["session_ref"] == "uesim01/primary"
        assert by_reader["reader-0"]["cellular"]["session"]["pdu_session_id"] is None
        assert by_reader["reader-1"]["cellular"]["placement"]["namespace"] == "oai"
        assert by_reader["reader-1"]["cellular"]["transport_contract"]["interface"] == "oaitun_ue1"

        _validate_resolved_cellular_readers(
            run,
            {"deployment_hash": "sha256:accepted-deployment"},
        )
        expect_failure(
            lambda: _validate_resolved_cellular_readers(
                run,
                {"deployment_hash": "sha256:different-deployment"},
            ),
            "does not match the freshly eligible deployment",
        )

        bad_manifest = deepcopy(json.loads((run / "model/source-manifest.json").read_text()))
        bad_manifest["reader_ues"]["reader-1"] = "uesim01"
        (run / "model/source-manifest.json").write_text(json.dumps(bad_manifest), encoding="utf-8")
        expect_failure(
            lambda: _write_resolved_cellular_readers(run, loaded, attachment),
            "differs from the prepared workload",
        )

        legacy_run = root / "legacy-run"
        (legacy_run / "model").mkdir(parents=True)
        (legacy_run / "model/source-manifest.json").write_text(
            json.dumps({"schema_version": 1}),
            encoding="utf-8",
        )
        _validate_resolved_cellular_readers(
            legacy_run,
            {"deployment_hash": "unused"},
        )

    print("Accepted-deployment cellular reader binding contract OK")


if __name__ == "__main__":
    main()
