"""Shared Cellular Ambient-IoT workload fixtures."""

from __future__ import annotations


def scenario():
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
        "model": {},
        "mqtt": {
            "qos": 1,
            "payload_bytes": 0,
            "topic_prefix": "synthran",
        },
        "devices": {"tag-001": {}, "tag-002": {}},
        "composition": {
            "schema_version": 1,
            "cellular_readers": {
                "bindings": {
                    "reader-0": {"ue": "uesim01"},
                    "reader-1": {"ue": "uesim02"},
                }
            },
        },
    }
