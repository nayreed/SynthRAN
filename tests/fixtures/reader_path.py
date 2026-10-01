"""Shared deterministic reader-path fixtures for source tests."""

from __future__ import annotations

from copy import deepcopy

from synthran.deployment_state import content_hash
from synthran.services.mqtt import build_mqtt_service_intent, seal_mqtt_service_endpoint


def execution(reader, ue, address, *, interface, execution):
    return {
        "reader_id": reader,
        "execution_ref": f"{reader}/live",
        "ue": {"device": ue, "index": 1, "imsi": "001010000000001"},
        "session": {
            "session_ref": f"{ue}/primary",
            "slice": "slice1",
            "sst": "1",
            "sd": "EMPTY",
            "dnn": "internet",
        },
        "live": {
            "address": address,
            "interface": interface,
            "execution_kind": "physical"
            if execution["kind"] == "physical_host"
            else "software",
            "execution": execution,
            "accepted_user_plane_probe": {
                "verified": True,
                "source_address": address,
                "source_interface": interface,
            },
        },
    }


def executions(shared=False):
    first = execution(
        "reader-0",
        "qhat01" if shared else "uesim01",
        "12.1.1.11",
        interface="wwan0" if shared else "oaitun_ue1",
        execution={"kind": "physical_host", "host": "qhat01"}
        if shared
        else {
            "kind": "software_namespace",
            "namespace": "oai",
            "pod": "oai-nr-ue-abc",
            "container": "nr-ue",
            "pod_uid": "fixture-pod-uid",
        },
    )
    if shared:
        second = deepcopy(first)
        second["reader_id"] = "reader-1"
        second["execution_ref"] = "reader-1/live"
    else:
        second = execution(
            "reader-1",
            "uesim02",
            "14.1.1.11",
            interface="oaitun_ue1",
            execution={
                "kind": "software_namespace",
                "namespace": "oai",
                "pod": "oai-nr-ue2-abc",
                "container": "nr-ue",
                "pod_uid": "fixture-pod-uid",
            },
        )
        second["ue"].update({"index": 2, "imsi": "001010000000002"})
        second["session"].update(
            {
                "session_ref": "uesim02/primary",
                "slice": "slice2",
                "sd": "100000",
                "dnn": "streaming",
            }
        )
    document = {
        "schema_version": 1,
        "deployment_hash": "sha256:deployment",
        "composition_hash": "sha256:composition",
        "live_evidence_observed_at": "2026-09-28T23:50:00Z",
        "readers": [first, second],
    }
    document["execution_hash"] = content_hash(document)
    return document


def service():
    intent = build_mqtt_service_intent(
        {"broker_address": "172.28.2.77", "port": 1883, "topic_prefix": "synthran"},
        {"nodes": {"core": "sopnode-f2", "ran": "sopnode-f3", "broker": "sopnode-f2"}},
        service_id="mqtt-path-test",
        deployment_hash="sha256:deployment",
        workload_schema_version=2,
        composition_hash="sha256:composition",
    )
    sealed = seal_mqtt_service_endpoint(
        intent,
        resolved_address="172.28.2.77",
        local_addresses=["172.28.2.77", "10.10.0.2"],
    )
    sealed["observed_at"] = "2026-09-28T23:51:00Z"
    return intent, sealed
