"""Package dependency direction, with today's exceptions recorded explicitly."""

from __future__ import annotations

import sys
import unittest

import yaml

from tests.fixtures.source_analysis import (
    ROOT,
    FROZEN_PREFIXES,
    dynamic_imports,
    imports_of,
    internal_target,
    module_files,
)

RULES = ROOT / "docs/architecture/import-layers.yml"
INVENTORY = ROOT / "docs/architecture/module-inventory.yml"
STDLIB = set(sys.stdlib_module_names) | {"__future__"}


def _layers() -> dict[str, str]:
    inventory = yaml.safe_load(INVENTORY.read_text(encoding="utf-8"))
    layers = {name: record["layer"] for name, record in inventory["modules"].items()}
    for name, path in module_files().items():
        if path.startswith("synthran/model/"):
            layers[name] = "frozen-model"
        elif path.startswith("synthran/ambient_iot/"):
            layers[name] = "frozen-ambient-iot"
    return layers


def internal_edges() -> set[tuple[str, str]]:
    edges = set()
    for source in module_files():
        for edge in imports_of(source):
            target = internal_target(edge.target)
            if target and target != source:
                edges.add((source, target))
    return edges


def violations(rules: dict, layers: dict[str, str]) -> set[tuple[str, str]]:
    allowed = rules["allowed"]
    modules = rules.get("allowed_modules", {})
    found = set()
    for source, target in internal_edges():
        source_layer, target_layer = layers[source], layers[target]
        if source_layer == target_layer or target == "synthran":
            continue
        if target_layer in allowed[source_layer]:
            continue
        if target in modules.get(source_layer, []):
            continue
        found.add((source, target))
    return found


class ImportLayerTests(unittest.TestCase):
    maxDiff = None

    @classmethod
    def setUpClass(cls) -> None:
        cls.rules = yaml.safe_load(RULES.read_text(encoding="utf-8"))
        cls.layers = _layers()

    def test_rules_cover_every_layer(self) -> None:
        layers = set(self.layers.values())
        self.assertLessEqual(layers, set(self.rules["allowed"]))
        layers = set(self.rules["allowed"])
        for source, targets in self.rules["allowed"].items():
            self.assertLessEqual(set(targets), layers, source)

    def test_only_recorded_violations_exist(self) -> None:
        recorded = {
            (entry["source"], entry["target"]) for entry in self.rules["exceptions"]
        }
        observed = violations(self.rules, self.layers)
        self.assertEqual(
            sorted(observed - recorded), [], "new import crosses a layer boundary"
        )
        self.assertEqual(
            sorted(recorded - observed),
            [],
            "resolved exception is still recorded; remove it",
        )
        for entry in self.rules["exceptions"]:
            for key in ("owner", "reason", "resolution"):
                self.assertTrue(entry.get(key), (entry["source"], key))

    def test_core_and_agents_import_only_the_standard_library(self) -> None:
        for name, layer in self.layers.items():
            if layer not in {"core", "agents"}:
                continue
            for edge in imports_of(name):
                root = edge.target.split(".")[0]
                if layer == "core" and internal_target(edge.target):
                    self.assertEqual(
                        self.layers[internal_target(edge.target)], "core", edge
                    )
                    continue
                self.assertIn(root, STDLIB, edge)

    def test_frozen_modules_keep_only_their_recorded_package_edges(self) -> None:
        observed = {
            (source, target)
            for source, target in internal_edges()
            if module_files()[source].startswith(FROZEN_PREFIXES)
            and not module_files()[target].startswith(FROZEN_PREFIXES)
        }
        recorded = {
            (entry["source"], entry["target"]) for entry in self.rules["frozen_edges"]
        }
        self.assertEqual(observed, recorded)

    def test_dynamic_imports_are_constant_and_recorded(self) -> None:
        observed = []
        for name, path in sorted(module_files().items()):
            if path.startswith(FROZEN_PREFIXES):
                continue
            for line, function, target in dynamic_imports(path):
                self.assertIsNotNone(
                    target, f"{path}:{line}: {function} needs a literal module name"
                )
                observed.append({"module": name, "call": function, "target": target})
        self.assertEqual(observed, self.rules["dynamic_imports"])


if __name__ == "__main__":
    unittest.main()
