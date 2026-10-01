"""Validate committed configuration through the production parsing contracts."""

from __future__ import annotations

import json
from pathlib import Path
import tomllib
import unittest

from jsonschema import Draft202012Validator
import yaml

from synthran import qualification, scenario
from synthran.profile_validation import validate_network_profile, validate_ue_catalog

ROOT = Path(__file__).resolve().parents[1]


class SourceConfigurationTests(unittest.TestCase):
    def test_deployment_matrix_schema_and_document_are_valid(self) -> None:
        schema_path = ROOT / "synthran/configs/deployment-matrix.schema.json"
        schema = json.loads(schema_path.read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(schema)
        qualification.load_matrix()

    def test_all_committed_network_profiles_are_valid(self) -> None:
        paths = sorted(
            (ROOT / "deployment/group_vars/all").glob("network_profile_*.yaml")
        )
        self.assertTrue(paths, "no committed network profiles found")
        for path in paths:
            with self.subTest(path=path.relative_to(ROOT)):
                validate_network_profile(
                    yaml.safe_load(path.read_text(encoding="utf-8"))
                )

    def test_committed_ue_catalog_is_valid(self) -> None:
        path = ROOT / "deployment/group_vars/all/ue_catalog.yaml"
        validate_ue_catalog(yaml.safe_load(path.read_text(encoding="utf-8")))

    def test_topology_covers_and_validates_every_supported_core_ran_pair(self) -> None:
        path = ROOT / "deployment/topology.yml"
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertEqual(set(document["rans"]), scenario.SUPPORTED_RANS)
        for ran in scenario.SUPPORTED_RANS:
            self.assertEqual(set(document["rans"][ran]), scenario.SUPPORTED_CORES)
            for core in scenario.SUPPORTED_CORES:
                with self.subTest(ran=ran, core=core):
                    scenario._validate_selected_topology(
                        {
                            "ran": ran,
                            "core": core,
                            "topology_file": str(path),
                        }
                    )

    def test_reference_ambient_iot_configuration_is_well_formed(self) -> None:
        path = ROOT / "synthran/configs/reference.yml"
        document = yaml.safe_load(path.read_text(encoding="utf-8"))
        self.assertIsInstance(document, dict)
        for section in ("model", "mqtt", "devices"):
            self.assertIsInstance(document.get(section), dict)
        self.assertTrue(document["devices"])

    def test_repository_metadata_configs_parse(self) -> None:
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
            "project"
        ]
        self.assertEqual(project["name"], "synthran")
        self.assertTrue(project["version"])
        self.assertTrue(project["requires-python"])

        citation = yaml.safe_load((ROOT / "CITATION.cff").read_text(encoding="utf-8"))
        self.assertIsInstance(citation, dict)
        self.assertTrue(citation.get("cff-version"))
        self.assertTrue(citation.get("title"))


if __name__ == "__main__":
    unittest.main()
