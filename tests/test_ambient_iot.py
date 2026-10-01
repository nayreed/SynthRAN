"""Authoritative model invariants formerly checked by study qualification."""

import copy
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unittest

import numpy as np
import simpy
import yaml

from synthran.ambient_iot import AmbientIoTRunner
from synthran.ambient_iot.config import TraceEnergySource, energy_sources
from synthran.ambient_iot.delivery import EARLIEST_DECODE, select_observations
from synthran.model.capacitor import Capacitor, CapacitorParams
from synthran.model.receiver import decode_receptions
from synthran.workload.bundle import validate_bundle
from synthran.workload.trace import generate

ROOT = Path(__file__).resolve().parents[1]


def scenario():
    value = yaml.safe_load((ROOT / "synthran/configs/reference.yml").read_text())
    from tools.check_cellular_reader_workload import scenario as composed_scenario

    value["deployment"] = composed_scenario()["deployment"]
    value["model"]["seed"] = 4242
    value["model"]["duration_seconds"] = 3.5
    value["model"].pop("duration_ms", None)
    value["model"]["energy"] = {
        "mode": "always_powered",
        "source": "trace",
        "constant_power_w": 0.0,
        "repeat": False,
    }
    value["model"]["controller"]["max_startup_time_ms"] = 0
    value["devices"] = {
        "tag-1": {
            "energy_mode": "always_powered",
            "sensing_interval_ms": 500,
            "sensing_phase_ms": 100,
            "x": 10,
            "y": 0,
        }
    }
    value["composition"] = {
        "schema_version": 1,
        "cellular_readers": {
            "bindings": {"reader-0": {"ue": value["deployment"]["ues"][0]}}
        },
    }
    return value


class CapacitorTests(unittest.TestCase):
    def capacitor(self, **kwargs):
        parameters = dict(dt=0.001, R_series=5000, R_leakage=math.inf, C=300e-6)
        parameters.update(kwargs)
        return Capacitor(
            simpy.Environment(),
            0,
            CapacitorParams(**parameters),
            keep_logs=False,
            initial_voltage=0,
            voltage_max=2,
        )

    def test_closed_form_rc_voltage(self):
        cap = self.capacitor()
        cap.voltage_source = 1
        cap.advance(seconds=0.5)
        self.assertAlmostEqual(
            cap.voltage, 1 - math.exp(-0.5 / (5000 * 300e-6)), places=12
        )

    def test_zero_source_cannot_charge_empty_capacitor(self):
        cap = self.capacitor()
        cap.voltage_source = 0
        cap.advance(seconds=1)
        self.assertEqual(cap.energy, 0)

    def test_energy_accounting_closes(self):
        cap = self.capacitor(R_leakage=100000)
        cap.voltage_source = 2
        initial = cap.energy
        cap.advance(load_current=0.00012, seconds=2)
        account = cap.energy_account
        inputs = initial + account["source_j"]
        outputs = cap.energy + sum(
            account[k] for k in ("series_loss_j", "leakage_j", "load_j", "clamp_loss_j")
        )
        self.assertAlmostEqual(inputs, outputs, delta=max(1e-12, abs(inputs) * 1e-9))
        self.assertTrue(all(value >= 0 for value in account.values()))


class EnergyTests(unittest.TestCase):
    def test_constant_source_is_time_invariant(self):
        for power in (0, 0.00125):
            source = TraceEnergySource(
                simpy.Environment(), {"constant_power_w": power, "repeat": False}
            )
            for t in (0, 0.1, 1, 99):
                self.assertEqual(source.power_at(t), power)

    def test_irregular_trace_uses_actual_timestamps(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.csv"
            path.write_text("time_s,power_w\n0,.0001\n.2,.0002\n1.3,.0004\n2,.0008\n")
            source = TraceEnergySource(
                simpy.Environment(),
                {"trace": str(path), "interpolation": "hold", "repeat": False},
            )
            for stamp, power in (
                (0.1, 0.0001),
                (0.2, 0.0002),
                (1.29, 0.0002),
                (1.3, 0.0004),
                (2.5, 0.0008),
            ):
                self.assertAlmostEqual(source.power_at(stamp), power, places=15)

    def test_common_and_independent_seeded_energy(self):
        devices = {"tag-1": {}, "tag-2": {}}
        names = {0: "tag-1", 1: "tag-2"}
        base = {
            "source": "lognormal",
            "mean_power_w": 0.001,
            "coefficient_of_variation": 1,
            "sample_interval_s": 0.1,
            "correlation_time_s": 0.5,
        }

        def build(kind):
            return energy_sources(
                simpy.Environment(),
                {**base, "correlation": kind},
                devices,
                names,
                10000,
                77,
                None,
            )

        common = build("common")
        independent = build("independent")
        repeated = build("independent")
        np.testing.assert_array_equal(common[0].values, common[1].values)
        self.assertFalse(np.array_equal(independent[0].values, independent[1].values))
        np.testing.assert_array_equal(independent[0].values, repeated[0].values)


class ReceiverTests(unittest.TestCase):
    @staticmethod
    def packet(power, start=0, end=5):
        return {
            "rssi_dbm": power,
            "sensitivity_dbm": -100,
            "start_ms": start,
            "end_ms": end,
            "energy_complete": True,
        }

    def test_singleton_collision_and_adjacent_airtime(self):
        self.assertEqual(
            decode_receptions([self.packet(-60)], 1e-12, 3, 0.9, False)[0]["outcome"],
            "decoded",
        )
        overlap = decode_receptions(
            [self.packet(-60), self.packet(-60)], 1e-12, 3, 0.9, False
        )
        adjacent = decode_receptions(
            [self.packet(-60), self.packet(-60, 5, 10)], 1e-12, 3, 0.9, False
        )
        self.assertEqual([p["outcome"] for p in overlap], ["collision", "collision"])
        self.assertEqual([p["outcome"] for p in adjacent], ["decoded", "decoded"])

    def test_sic_recovers_weaker_packet_only_after_capture(self):
        packets = [self.packet(-50), self.packet(-60)]
        off = decode_receptions(packets, 1e-12, 3, 1, False)
        on = decode_receptions(packets, 1e-12, 3, 1, True)
        self.assertEqual([p["outcome"] for p in off], ["capture", "collision"])
        self.assertEqual([p["outcome"] for p in on], ["capture", "sic_recovered"])
        self.assertEqual(on[1]["decode_stage"], 1)


class DeliveryPolicyTests(unittest.TestCase):
    @staticmethod
    def observation(event_id, reader_id, *, decode_ms, rssi_dbm, index):
        return {
            "schema_version": 1,
            "observation_index": index,
            "event_id": event_id,
            "device_id": "tag-1",
            "model_device_id": 0,
            "reader_id": reader_id,
            "model_reader_id": int(reader_id.rsplit("-", 1)[1]),
            "sequence": 1,
            "value": 10,
            "timing": {
                "generated_time_ms": 10.0,
                "transmission_start_ms": 12.0,
                "transmission_end_ms": 15.0,
                "decode_time_ms": decode_ms,
            },
            "radio": {"rssi_dbm": rssi_dbm},
        }

    def test_earliest_decode_then_rssi_then_first_seen_owns_delivery(self):
        observations = [
            self.observation(
                "early", "reader-0", decode_ms=20.0, rssi_dbm=-60.0, index=0
            ),
            self.observation(
                "early", "reader-1", decode_ms=18.0, rssi_dbm=-80.0, index=1
            ),
            self.observation(
                "rssi", "reader-0", decode_ms=30.0, rssi_dbm=-70.0, index=2
            ),
            self.observation(
                "rssi", "reader-1", decode_ms=30.0, rssi_dbm=-60.0, index=3
            ),
            self.observation(
                "tie", "reader-0", decode_ms=40.0, rssi_dbm=-65.0, index=4
            ),
            self.observation(
                "tie", "reader-1", decode_ms=40.0, rssi_dbm=-65.0, index=5
            ),
        ]
        selected = select_observations(observations, policy=EARLIEST_DECODE)
        self.assertEqual(
            {row["event_id"]: row["reader_id"] for row in selected},
            {"early": "reader-1", "rssi": "reader-1", "tie": "reader-0"},
        )
        self.assertEqual(
            [row["event_id"] for row in selected], ["early", "rssi", "tie"]
        )

    def test_unknown_delivery_policy_is_rejected(self):
        with self.assertRaisesRegex(
            ValueError, "unsupported Ambient-IoT delivery policy"
        ):
            select_observations([], policy="unknown")


class ModelLineageTests(unittest.TestCase):
    def test_sensing_opportunities_are_periodic_without_catchup(self):
        result = AmbientIoTRunner(scenario()).run()
        rows = result["controllers"][0].opportunities
        self.assertEqual(
            [round(r["time_ms"], 6) for r in rows], list(range(100, 3500, 500))
        )
        self.assertEqual([r["opportunity_index"] for r in rows], list(range(7)))

    def test_repeatable_reader_lineage_and_bundle_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "scenario.yml"
            config.write_text(yaml.safe_dump(scenario()))
            for target in ("one", "two"):
                generate(config, root / target)
            one = root / "one"
            manifest = validate_bundle(one)
            events = [
                json.loads(line)
                for line in (one / "events.jsonl").read_text().splitlines()
            ]
            self.assertTrue(events)
            self.assertEqual(
                (one / "events.jsonl").read_bytes(),
                (root / "two/events.jsonl").read_bytes(),
            )
            samples = [
                json.loads(line)
                for line in (one / "ambient_iot/sample-events.jsonl")
                .read_text()
                .splitlines()
            ]
            ids = {r["event_id"] for r in samples if r.get("kind") == "generated"}
            self.assertEqual(manifest["schema_version"], 2)
            self.assertEqual(manifest["event_count"], len(events))
            self.assertTrue(manifest["transformation"]["generation_age_valid"])
            self.assertEqual(len({event["event_id"] for event in events}), len(events))
            for event in events:
                self.assertIn(event["event_id"], ids)
                self.assertEqual(event["reader_id"], "reader-0")
                self.assertNotIn("gateway", event)
                self.assertLessEqual(event["generated_time_s"], event["decode_time_s"])
                self.assertEqual(
                    event["payload_sha256"],
                    hashlib.sha256(event["payload"].encode()).hexdigest(),
                )
            with (one / "events.jsonl").open("a") as stream:
                stream.write("{}\n")
            with self.assertRaises(ValueError):
                validate_bundle(one)


if __name__ == "__main__":
    unittest.main()
