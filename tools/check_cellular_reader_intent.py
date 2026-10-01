#!/usr/bin/env python3
"""Contract checks for versioned Cellular Ambient-IoT Reader intent."""

from __future__ import annotations

from synthran.composition.readers import (
    CELLULAR_READER_MODE,
    LEGACY_SENSOR_GATEWAY_MODE,
    cellular_reader_intent,
    composition_mode,
)


def expect_failure(action, fragment):
    try:
        action()
    except ValueError as exc:
        assert fragment in str(exc), exc
    else:
        raise AssertionError(f"expected failure containing {fragment!r}")


def composed():
    return {
        "devices": {
            "tag-001": {"x": 0, "y": 0},
            "tag-002": {"x": 1, "y": 0},
        },
        "composition": {
            "schema_version": 1,
            "cellular_readers": {
                "bindings": {
                    "reader-0": {"ue": "qhat01"},
                    "reader-1": {"ue": "qhat10"},
                }
            },
        },
    }


def main():
    scenario = composed()
    intent = cellular_reader_intent(scenario)
    assert intent == {
        "schema_version": 1,
        "mode": CELLULAR_READER_MODE,
        "allow_shared_ue": False,
        "bindings": {
            "reader-0": {"ue": "qhat01"},
            "reader-1": {"ue": "qhat10"},
        },
    }
    assert composition_mode(scenario) == CELLULAR_READER_MODE

    aggregation = composed()
    aggregation["composition"]["cellular_readers"]["allow_shared_ue"] = True
    aggregation["composition"]["cellular_readers"]["bindings"]["reader-1"] = {
        "ue": "qhat01"
    }
    assert cellular_reader_intent(aggregation)["allow_shared_ue"] is True

    legacy = {"devices": {"tag-001": {"gateway": "qhat01"}}}
    assert cellular_reader_intent(legacy) is None
    assert composition_mode(legacy) == LEGACY_SENSOR_GATEWAY_MODE

    mixed = composed()
    mixed["devices"]["tag-001"]["gateway"] = "qhat01"
    expect_failure(
        lambda: cellular_reader_intent(mixed),
        "competing authorities",
    )

    bad_version = composed()
    bad_version["composition"]["schema_version"] = 2
    expect_failure(
        lambda: cellular_reader_intent(bad_version),
        "unsupported composition schema_version",
    )

    missing_bindings = composed()
    del missing_bindings["composition"]["cellular_readers"]["bindings"]
    expect_failure(
        lambda: cellular_reader_intent(missing_bindings),
        "bindings must be a non-empty mapping",
    )

    extra_binding_field = composed()
    extra_binding_field["composition"]["cellular_readers"]["bindings"]["reader-0"][
        "session"
    ] = "invented"
    expect_failure(
        lambda: cellular_reader_intent(extra_binding_field),
        "exactly one 'ue' reference",
    )

    bad_reader = composed()
    bad_reader["composition"]["cellular_readers"]["bindings"]["reader/0"] = bad_reader[
        "composition"
    ]["cellular_readers"]["bindings"].pop("reader-0")
    expect_failure(
        lambda: cellular_reader_intent(bad_reader),
        "safe identity characters",
    )

    bad_ue = composed()
    bad_ue["composition"]["cellular_readers"]["bindings"]["reader-0"] = {
        "ue": "../../qhat01"
    }
    expect_failure(
        lambda: cellular_reader_intent(bad_ue),
        "safe identity characters",
    )

    extra_top_level = composed()
    extra_top_level["composition"]["future"] = {}
    expect_failure(
        lambda: cellular_reader_intent(extra_top_level),
        "exactly schema_version and cellular_readers",
    )

    extra_reader_field = composed()
    extra_reader_field["composition"]["cellular_readers"]["strategy"] = "implicit"
    expect_failure(
        lambda: cellular_reader_intent(extra_reader_field),
        "unsupported composition.cellular_readers field",
    )

    print("Cellular Ambient-IoT Reader intent contract OK")


if __name__ == "__main__":
    main()
