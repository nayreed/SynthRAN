"""Regressions for the separately owned live wrong-route qualification helper."""

import copy
import json
from pathlib import Path
import tempfile
import unittest

from synthran.execution.wrong_route import WrongRouteOverride


def software_path():
    return {
        "path_id": "path-1",
        "ue_device": "uesim01",
        "source": {
            "address": "12.1.1.11",
            "interface": "oaitun_ue1",
            "execution": {
                "kind": "software_namespace",
                "namespace": "oai",
                "pod": "oai-nr-ue-1",
                "container": "nr-ue",
                "pod_uid": "pod-uid",
            },
        },
        "destination": {"address": "172.28.2.77", "port": 1883, "protocol": "tcp"},
    }


class FakeNamespace:
    def __init__(self, *, native_interface="eth0", include_net1=True):
        self.native_interface = native_interface
        self.include_net1 = include_net1
        self.rules = []
        self.routes = []
        self.mutations = []

    def __call__(self, argv):
        if argv[0].endswith("kubectl"):
            argv = argv[argv.index("--") + 1 :]
        if argv[:3] == ["ip", "-j", "-4"]:
            command = argv[3:]
            if command[:2] == ["addr", "show"]:
                rows = [
                    {
                        "ifname": "oaitun_ue1",
                        "addr_info": [{"family": "inet", "local": "12.1.1.11"}],
                    }
                ]
                rows.append(
                    {
                        "ifname": "eth0",
                        "addr_info": [{"family": "inet", "local": "10.244.0.20"}],
                    }
                )
                if self.include_net1:
                    rows.append(
                        {
                            "ifname": "net1",
                            "addr_info": [{"family": "inet", "local": "192.168.3.210"}],
                        }
                    )
                return json.dumps(rows)
            if command[:2] == ["route", "get"]:
                if "from" not in command:
                    return json.dumps([{"dev": self.native_interface}])
                return json.dumps(
                    [
                        {
                            "dev": self.native_interface
                            if self.rules and self.routes
                            else "oaitun_ue1"
                        }
                    ]
                )
            if command[:2] == ["rule", "show"]:
                return json.dumps(self.rules)
            if command[:3] == ["route", "show", "table"]:
                if command[3] == "all":
                    return json.dumps(self.routes)
                table = int(command[3])
                return json.dumps([row for row in self.routes if row["table"] == table])
        if argv[:2] == ["ip", "-4"]:
            kind, action, *rest = argv[2:]
            self.mutations.append(copy.deepcopy(argv[1:]))
            table = int(rest[rest.index("table") + 1])
            if kind == "route":
                if action == "add":
                    self.routes.append(
                        {
                            "table": table,
                            "dst": rest[0],
                            "dev": rest[rest.index("dev") + 1],
                        }
                    )
                else:
                    self.routes = [row for row in self.routes if row["table"] != table]
            elif kind == "rule":
                priority = int(rest[rest.index("priority") + 1])
                if action == "add":
                    self.rules.append(
                        {
                            "priority": priority,
                            "table": table,
                            "src": rest[rest.index("from") + 1],
                            "dst": rest[rest.index("to") + 1],
                        }
                    )
                else:
                    self.rules = [
                        row for row in self.rules if row["priority"] != priority
                    ]
            return ""
        raise AssertionError(argv)


class WrongRouteQualificationTests(unittest.TestCase):
    def test_override_changes_route_and_cleanup_restores_selected_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            kernel = FakeNamespace()
            journal = Path(tmp) / "wrong-route.json"
            override = WrongRouteOverride(software_path(), journal, run=kernel)
            state = override.apply()
            self.assertEqual(state["status"], "active")
            self.assertEqual(state["wrong_interface"], "eth0")
            self.assertEqual(override.snapshot()["route"][0]["dev"], "eth0")
            cleaned = override.cleanup()
            self.assertEqual(cleaned["status"], "cleaned")
            self.assertEqual(override.snapshot()["route"][0]["dev"], "oaitun_ue1")
            self.assertEqual(kernel.rules, [])
            self.assertEqual(kernel.routes, [])

    def test_multiple_non_cellular_interfaces_select_native_destination_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            kernel = FakeNamespace(native_interface="eth0", include_net1=True)
            journal = Path(tmp) / "wrong-route.json"
            override = WrongRouteOverride(software_path(), journal, run=kernel)
            state = override.apply()
            self.assertEqual(state["wrong_interface"], "eth0")
            self.assertEqual(
                state["selection_basis"], "namespace_native_destination_route"
            )
            override.cleanup()

    def test_native_destination_path_equal_to_cellular_path_fails_before_mutation(self):
        with tempfile.TemporaryDirectory() as tmp:
            kernel = FakeNamespace(native_interface="oaitun_ue1")
            journal = Path(tmp) / "wrong-route.json"
            override = WrongRouteOverride(software_path(), journal, run=kernel)
            with self.assertRaisesRegex(
                ValueError, "no distinct namespace-native bypass path"
            ):
                override.apply()
            self.assertEqual(kernel.mutations, [])
            self.assertFalse(journal.exists())

    def test_interrupted_journal_can_reconcile_exact_owned_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            kernel = FakeNamespace()
            journal = Path(tmp) / "wrong-route.json"
            override = WrongRouteOverride(software_path(), journal, run=kernel)
            state = override.apply()
            state["pending"] = state["rule_command"]
            journal.write_text(json.dumps(state))
            cleaned = override.cleanup()
            self.assertEqual(cleaned["status"], "cleaned")
            self.assertEqual(kernel.rules, [])
            self.assertEqual(kernel.routes, [])
            self.assertEqual(override.snapshot()["route"][0]["dev"], "oaitun_ue1")

    def test_replaced_qualification_route_is_not_deleted(self):
        with tempfile.TemporaryDirectory() as tmp:
            kernel = FakeNamespace()
            journal = Path(tmp) / "wrong-route.json"
            override = WrongRouteOverride(software_path(), journal, run=kernel)
            override.apply()
            kernel.routes[0]["dev"] = "unexpected0"
            before = copy.deepcopy(kernel.mutations)
            with self.assertRaisesRegex(ValueError, "route slot was replaced"):
                override.cleanup()
            self.assertEqual(kernel.mutations, before)


if __name__ == "__main__":
    unittest.main()
