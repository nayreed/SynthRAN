"""Shared reader delivery and translation fixtures."""

from __future__ import annotations

import copy
from datetime import datetime, timedelta, timezone

from synthran.execution.path import build_reader_path_plan
from synthran.execution.translation import matching_translations, seal
from tests.fixtures.reader_path import executions, service



def fixture():
    plan = build_reader_path_plan(executions(shared=True), service()[1])
    path = plan["paths"][0]
    events = [
        {
            "event_id": "sample-1",
            "device": "tag-1",
            "reader_id": "reader-0",
            "topic": "synthran/tag-1",
            "payload_sha256": "abc",
        }
    ]
    publishers = [
        {
            "record_type": "session",
            "path_id": path["path_id"],
            "run_id": "run-1",
            "client_id": "sr-client",
            "bind_address": path["source"]["address"],
            "socket_source": [path["source"]["address"], 45123],
            "socket_peer": [path["destination"]["address"], 1883],
        },
        {
            "record_type": "publish",
            "path_id": path["path_id"],
            "run_id": "run-1",
            "event_id": "sample-1",
            "reader_id": "reader-0",
            "accepted": True,
            "payload_sha256": "abc",
        },
    ]
    receipts = [
        {
            "record_type": "receipt",
            "event_id": "sample-1",
            "device": "tag-1",
            "topic": "synthran/tag-1",
            "payload_sha256": "abc",
            "retained": False,
        }
    ]
    connections = (
        "New client connected from 12.1.1.11:45123 as sr-client (p2, c1, k60)."
    )
    snapshot = {"route": [{"dev": "wwan0"}]}
    routes = {
        path["path_id"]: {
            "path": path,
            "status": "active",
            "after": snapshot,
            "post_publish": copy.deepcopy(snapshot),
        }
    }
    return [plan, events, publishers, receipts, connections, routes]


def nat_fixture():
    values = fixture()
    plan = values[0]
    path = plan["paths"][0]
    session = values[2][0]
    epoch = datetime(2026, 9, 29, 12, tzinfo=timezone.utc)
    session["anchor_epoch_ns"] = int(epoch.timestamp() * 1e9)
    values[2].append(
        {
            "record_type": "session_end",
            "run_id": session["run_id"],
            "ended_utc": (epoch + timedelta(seconds=60)).isoformat(),
        }
    )
    values[4] = "New client connected from 10.244.1.7:45123 as sr-client (p2, c1, k60)."
    context = {
        "core": "open5gs",
        "namespace": "open5gs",
        "operation_id": "op-1",
        "configuration_hash": "sha256:config",
        "deployment_hash": plan["deployment_hash"],
        "path_plan_hash": plan["path_plan_hash"],
    }
    authority = seal(
        {
            "schema_version": 1,
            **context,
            "path_id": path["path_id"],
            "observed_at": (epoch - timedelta(seconds=10)).isoformat(),
            "pods": [
                {
                    "pod": "upf1",
                    "pod_uid": "pod-uid",
                    "containers": [
                        {"name": "upf", "container_id": "containerd://test"}
                    ],
                }
            ],
        },
        "authority_hash",
    )
    destination = session["socket_peer"][0]
    line = (
        f"ipv4 2 tcp 6 431999 ESTABLISHED src=12.1.1.11 dst={destination} sport=45123 dport=1883 "
        f"src={destination} dst=10.244.1.7 sport=1883 dport=45123 [ASSURED] mark=0 use=1"
    )
    record = seal(
        {
            "schema_version": 2,
            "kind": "netfilter_conntrack",
            **context,
            "path_id": path["path_id"],
            "authority_hash": authority["authority_hash"],
            "run_id": session["run_id"],
            "client_id": session["client_id"],
            "pod": "upf1",
            "pod_uid": "pod-uid",
            "container": "upf",
            "container_id": "containerd://test",
            "observed_at": (epoch + timedelta(seconds=5)).isoformat(),
            **matching_translations(
                [line], session["socket_source"], session["socket_peer"]
            )[0],
        },
        "translation_hash",
    )
    return values, record, authority, context
