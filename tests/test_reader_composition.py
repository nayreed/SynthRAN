"""Cellular Ambient-IoT Reader composition semantics independent of campaign code."""

import copy
import unittest

from synthran.composition.readers import (
    CELLULAR_READER_MODE,
    cellular_reader_intent,
    resolve_cellular_readers,
)


def readers():
    return [
        {"reader_id": "reader-0", "model_reader_id": 0, "x": 0.0, "y": 0.0},
        {"reader_id": "reader-1", "model_reader_id": 1, "x": 10.0, "y": 0.0},
    ]


def physical_ue():
    return {
        "device": "qhat01",
        "index": 1,
        "imsi": "001010000000006",
        "imsi_suffix": "0000000006",
        "slice": "slice1",
        "sst": "1",
        "sd": "EMPTY",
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
        "imsi": "001010000001121",
        "imsi_suffix": "0000001121",
        "slice": "slice2",
        "sst": "1",
        "sd": "100000",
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
            "pod_name_prefix": "oai-nr-ue-",
        },
    }


class ReaderCompositionTests(unittest.TestCase):
    def test_resolves_physical_and_software_ue_session_authority(self):
        resolved = resolve_cellular_readers(
            readers(),
            {"reader-0": {"ue": "qhat01"}, "reader-1": {"ue": "uesim01"}},
            [physical_ue(), software_ue()],
            deployment_hash="sha256:deployment-a",
        )
        self.assertEqual(resolved["schema_version"], 1)
        self.assertEqual(resolved["deployment_hash"], "sha256:deployment-a")
        self.assertFalse(resolved["allow_shared_ue"])

        by_reader = {item["reader_id"]: item for item in resolved["readers"]}
        physical = by_reader["reader-0"]["cellular"]
        software = by_reader["reader-1"]["cellular"]

        self.assertEqual(physical["ue"]["device"], "qhat01")
        self.assertEqual(physical["session"]["session_ref"], "qhat01/primary")
        self.assertIsNone(physical["session"]["pdu_session_id"])
        self.assertEqual(physical["placement"], {"host": "qhat01"})
        self.assertEqual(
            physical["transport_contract"],
            {"interface": "wwan0", "mode": "mbim", "mbim_session": 0},
        )

        self.assertEqual(software["ue"]["device"], "uesim01")
        self.assertEqual(software["session"]["session_ref"], "uesim01/primary")
        self.assertIsNone(software["session"]["pdu_session_id"])
        self.assertEqual(
            software["placement"],
            {"namespace": "oai", "pod_name_prefix": "oai-nr-ue-"},
        )
        self.assertEqual(software["transport_contract"], {"interface": "oaitun_ue1"})
        self.assertEqual(
            software["session"]["user_plane_probe"]["kind"], "oai-upf-tun0"
        )

        repeated = resolve_cellular_readers(
            readers(),
            {"reader-0": {"ue": "qhat01"}, "reader-1": {"ue": "uesim01"}},
            [physical_ue(), software_ue()],
            deployment_hash="sha256:deployment-a",
        )
        self.assertEqual(repeated, resolved)

    def test_invalid_binding_authorities_fail_closed(self):
        cases = []

        cases.append(
            (
                {"reader-0": {"ue": "qhat01"}},
                [physical_ue(), software_ue()],
                "missing for reader",
                False,
            )
        )
        cases.append(
            (
                {
                    "reader-0": {"ue": "qhat01"},
                    "reader-1": {"ue": "uesim01"},
                    "reader-2": {"ue": "qhat01"},
                },
                [physical_ue(), software_ue()],
                "unknown reader",
                False,
            )
        )
        cases.append(
            (
                {"reader-0": {"ue": "missing"}, "reader-1": {"ue": "uesim01"}},
                [physical_ue(), software_ue()],
                "unknown cellular UE",
                False,
            )
        )
        cases.append(
            (
                {"reader-0": {"ue": "qhat01"}, "reader-1": {"ue": "qhat01"}},
                [physical_ue(), software_ue()],
                "without explicit sharing",
                False,
            )
        )
        cases.append(
            (
                {
                    "reader-0": {"ue": "qhat01", "session": "invented"},
                    "reader-1": {"ue": "uesim01"},
                },
                [physical_ue(), software_ue()],
                "exactly one 'ue' reference",
                False,
            )
        )

        duplicate_ue = copy.deepcopy(physical_ue())
        duplicate_ue["imsi"] = "001010000009999"
        cases.append(
            (
                {"reader-0": {"ue": "qhat01"}, "reader-1": {"ue": "uesim01"}},
                [physical_ue(), duplicate_ue, software_ue()],
                "duplicate cellular UE identity",
                False,
            )
        )

        for bindings, contracts, fragment, shared in cases:
            with self.subTest(fragment=fragment):
                with self.assertRaisesRegex(ValueError, fragment):
                    resolve_cellular_readers(
                        readers(),
                        bindings,
                        contracts,
                        allow_shared_ue=shared,
                    )

    def test_shared_ue_requires_explicit_opt_in(self):
        binding = {"reader-0": {"ue": "qhat01"}, "reader-1": {"ue": "qhat01"}}
        with self.assertRaisesRegex(ValueError, "without explicit sharing"):
            resolve_cellular_readers(readers(), binding, [physical_ue()])

        resolved = resolve_cellular_readers(
            readers(),
            binding,
            [physical_ue()],
            allow_shared_ue=True,
        )
        self.assertTrue(resolved["allow_shared_ue"])
        self.assertEqual(
            {item["cellular"]["ue"]["device"] for item in resolved["readers"]},
            {"qhat01"},
        )

    def test_reader_name_matching_a_ue_does_not_select_that_ue_implicitly(self):
        colliding_reader = [
            {"reader_id": "qhat01", "model_reader_id": 0, "x": 0.0, "y": 0.0}
        ]
        resolved = resolve_cellular_readers(
            colliding_reader,
            {"qhat01": {"ue": "uesim01"}},
            [physical_ue(), software_ue()],
        )
        self.assertEqual(resolved["readers"][0]["reader_id"], "qhat01")
        self.assertEqual(
            resolved["readers"][0]["cellular"]["ue"]["device"],
            "uesim01",
        )
        self.assertEqual(
            resolved["readers"][0]["cellular"]["session"]["session_ref"],
            "uesim01/primary",
        )

    def test_intent_rejects_competing_sensor_gateway_authority(self):
        scenario = {
            "devices": {"tag-1": {"gateway": "qhat01"}},
            "composition": {
                "schema_version": 1,
                "cellular_readers": {
                    "bindings": {
                        "reader-0": {"ue": "qhat01"},
                    }
                },
            },
        }
        with self.assertRaisesRegex(ValueError, "competing authorities"):
            cellular_reader_intent(scenario)

        scenario["devices"]["tag-1"].pop("gateway")
        intent = cellular_reader_intent(scenario)
        self.assertEqual(intent["mode"], CELLULAR_READER_MODE)
        self.assertEqual(intent["bindings"], {"reader-0": {"ue": "qhat01"}})


if __name__ == "__main__":
    unittest.main()
