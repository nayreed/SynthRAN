"""Cellular Ambient-IoT Reader composition contracts."""

from __future__ import annotations

from copy import deepcopy

from synthran.composition.readers import resolve_cellular_readers


def expect_failure(action, fragment):
    try:
        action()
    except ValueError as exc:
        assert fragment in str(exc), exc
    else:
        raise AssertionError(f"expected failure containing {fragment!r}")


def readers():
    return [
        {"reader_id": "reader-0", "model_reader_id": 0, "x": 0.0, "y": 0.0},
        {"reader_id": "reader-1", "model_reader_id": 1, "x": 10.0, "y": 0.0},
    ]


def physical_ue():
    return {
        "device": "qhat01",
        "index": 1,
        "imsi": "001010000000001",
        "imsi_suffix": "000000001",
        "slice": "slice1",
        "sst": "1",
        "sd": "000001",
        "dnn": "internet",
        "address_cidr": "12.1.1.0/24",
        "user_plane_target": "12.1.1.1",
        "tunnel": {
            "host": "qhat01",
            "interface": "wwan0",
            "mode": "mbim",
            "mbim_session": 0,
        },
    }


def software_ue():
    return {
        "device": "uesim01",
        "index": 2,
        "imsi": "001010000000002",
        "imsi_suffix": "000000002",
        "slice": "slice2",
        "sst": "1",
        "sd": "000002",
        "dnn": "streaming",
        "address_cidr": "14.1.1.0/24",
        "user_plane_target": "12.1.1.1",
        "user_plane_probe": {
            "kind": "oai-upf-tun0",
            "interface": "tun0",
            "session_index": 0,
            "address": "12.1.1.1",
        },
        "tunnel": {
            "namespace": "oai",
            "interface": "oaitun_ue1",
            "pod_name_prefix": "oai-nr-ue2-",
        },
    }


def main():
    ue1 = physical_ue()
    ue2 = software_ue()
    unused = deepcopy(software_ue())
    unused.update({"device": "uesim99", "index": 99, "imsi": "001010000000099"})

    resolved = resolve_cellular_readers(
        readers(),
        {"reader-0": {"ue": "qhat01"}, "reader-1": {"ue": "uesim01"}},
        [ue1, ue2, unused],
        deployment_hash="sha256:deployment-a",
    )
    assert resolved["schema_version"] == 1
    assert resolved["deployment_hash"] == "sha256:deployment-a"
    assert resolved["allow_shared_ue"] is False
    assert resolved["composition_hash"].startswith("sha256:")
    assert len(resolved["readers"]) == 2

    by_reader = {item["reader_id"]: item for item in resolved["readers"]}
    physical = by_reader["reader-0"]
    software = by_reader["reader-1"]
    assert physical["cellular"]["ue"]["device"] == "qhat01"
    assert physical["cellular"]["session"]["session_ref"] == "qhat01/primary"
    assert physical["cellular"]["session"]["pdu_session_id"] is None
    assert physical["cellular"]["placement"] == {"host": "qhat01"}
    assert physical["cellular"]["transport_contract"] == {
        "interface": "wwan0",
        "mode": "mbim",
        "mbim_session": 0,
    }
    assert software["cellular"]["ue"]["device"] == "uesim01"
    assert software["cellular"]["session"]["session_ref"] == "uesim01/primary"
    assert software["cellular"]["placement"] == {
        "namespace": "oai",
        "pod_name_prefix": "oai-nr-ue2-",
    }
    assert software["cellular"]["transport_contract"] == {"interface": "oaitun_ue1"}
    assert software["cellular"]["session"]["user_plane_probe"]["kind"] == "oai-upf-tun0"
    assert "address" not in software["cellular"]["session"]
    assert "gateway" not in resolved

    same = resolve_cellular_readers(
        readers(),
        {"reader-0": {"ue": "qhat01"}, "reader-1": {"ue": "uesim01"}},
        [ue1, ue2, unused],
        deployment_hash="sha256:deployment-a",
    )
    assert same == resolved

    remapped = resolve_cellular_readers(
        readers(),
        {"reader-0": {"ue": "uesim01"}, "reader-1": {"ue": "qhat01"}},
        [ue1, ue2],
        deployment_hash="sha256:deployment-a",
    )
    assert remapped["composition_hash"] != resolved["composition_hash"]

    redeployed = resolve_cellular_readers(
        readers(),
        {"reader-0": {"ue": "qhat01"}, "reader-1": {"ue": "uesim01"}},
        [ue1, ue2],
        deployment_hash="sha256:deployment-b",
    )
    assert redeployed["composition_hash"] != resolved["composition_hash"]

    expect_failure(
        lambda: resolve_cellular_readers(
            readers(),
            {"reader-0": {"ue": "qhat01"}},
            [ue1, ue2],
        ),
        "missing for reader",
    )
    expect_failure(
        lambda: resolve_cellular_readers(
            readers(),
            {
                "reader-0": {"ue": "qhat01"},
                "reader-1": {"ue": "uesim01"},
                "reader-2": {"ue": "qhat01"},
            },
            [ue1, ue2],
        ),
        "unknown reader",
    )
    expect_failure(
        lambda: resolve_cellular_readers(
            readers(),
            {"reader-0": {"ue": "missing"}, "reader-1": {"ue": "uesim01"}},
            [ue1, ue2],
        ),
        "unknown cellular UE",
    )
    expect_failure(
        lambda: resolve_cellular_readers(
            readers(),
            {"reader-0": {"ue": "qhat01"}, "reader-1": {"ue": "qhat01"}},
            [ue1, ue2],
        ),
        "without explicit sharing",
    )

    shared = resolve_cellular_readers(
        readers(),
        {"reader-0": {"ue": "qhat01"}, "reader-1": {"ue": "qhat01"}},
        [ue1, ue2],
        allow_shared_ue=True,
    )
    assert shared["allow_shared_ue"] is True
    assert {item["cellular"]["ue"]["device"] for item in shared["readers"]} == {
        "qhat01"
    }

    expect_failure(
        lambda: resolve_cellular_readers(
            readers(),
            {
                "reader-0": {"ue": "qhat01", "session": "invented"},
                "reader-1": {"ue": "uesim01"},
            },
            [ue1, ue2],
        ),
        "exactly one 'ue' reference",
    )

    print("Cellular Ambient-IoT Reader composition contract OK")


def test_cellular_reader_composition_contract():
    main()


if __name__ == "__main__":
    main()
