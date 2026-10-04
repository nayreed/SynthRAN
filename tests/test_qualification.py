"""Qualification policy and catalog semantics, without infrastructure mutation."""

import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from jsonschema import Draft202012Validator, ValidationError
import yaml

from synthran.testbed import candidates
from synthran.qualification import matrix as qualification_matrix
from synthran.testbed import scenario
from synthran.testbed.state import build_ue_map, interface_matches_pattern
from synthran.testbed.inventory import resolve_network_profile

ROOT = Path(__file__).resolve().parents[1]


def interface_satisfies(pattern: str, interface: str, index: int) -> bool:
    if "{n}" in pattern:
        return interface_matches_pattern(pattern, interface)
    return interface == pattern.format(index=index)


class QualificationMatrixTests(unittest.TestCase):
    def setUp(self):
        self.matrix = candidates.load_matrix()

    def test_schema_is_valid_and_catalog_covers_declared_architecture(self):
        schema = json.loads(
            (candidates.CONFIGS / "deployment-matrix.schema.json").read_text()
        )
        Draft202012Validator.check_schema(schema)
        rows = self.matrix["rows"]
        self.assertEqual(len(rows), 27)
        self.assertEqual({r["core"] for r in rows}, scenario.SUPPORTED_CORES)
        self.assertEqual({r["ran"] for r in rows}, scenario.SUPPORTED_RANS)
        self.assertEqual({r["platform"] for r in rows}, scenario.SUPPORTED_PLATFORMS)
        self.assertEqual(
            {r["radio_unit"] for r in rows if r["platform"] == "r2lab"},
            scenario.SUPPORTED_R2LAB_RADIOS,
        )
        topology = yaml.safe_load((ROOT / "deployment/topology.yml").read_text())
        for row in rows:
            self.assertIn(row["core"], topology["rans"][row["ran"]])

    def test_missing_duplicate_and_unknown_coordinates_fail_closed(self):
        for mutation in (
            lambda d: d["rows"].pop(),
            lambda d: d["rows"].append(copy.deepcopy(d["rows"][0])),
            lambda d: d["rows"][0].update(core="unknown"),
            lambda d: d.update(schema_version=2),
        ):
            with self.subTest(mutation=mutation):
                data = copy.deepcopy(self.matrix)
                mutation(data)
                with self.assertRaises((ValueError, ValidationError)):
                    candidates.validate_matrix(data)

    def test_stable_row_selector_and_github_matrix_use_canonical_rows(self):
        rows = self.matrix["rows"]
        for row in rows:
            self.assertEqual(
                candidates.deployment_row_by_id(row["id"])["id"], row["id"]
            )
        for invalid in ("", " ", "not-a-real-row"):
            with self.assertRaises(ValueError):
                candidates.deployment_row_by_id(invalid)

        generated = qualification_matrix.github_matrix()["include"]
        self.assertEqual([entry["id"] for entry in generated], [r["id"] for r in rows])
        self.assertEqual(len(generated), 27)
        for entry, row in zip(generated, rows, strict=True):
            self.assertEqual(entry["core"], row["core"])
            self.assertEqual(entry["ran"], row["ran"])
            self.assertEqual(entry["platform"], row["platform"])
            self.assertEqual(entry["radio_unit"], row["radio_unit"])
            unsupported = row["state"] == "unsupported"
            self.assertEqual(entry["expected"], "reject" if unsupported else "qualify")
            self.assertEqual(entry["needs_reference"], not unsupported)
            self.assertEqual(
                entry["needs_open5gs"],
                not unsupported and row["core"] == "open5gs",
            )
            self.assertEqual(
                entry["needs_free5gc"],
                not unsupported and row["core"] == "free5gc",
            )
            self.assertEqual(
                entry["needs_ueransim_chart"],
                not unsupported
                and row["ran"] == "ueransim"
                and row["core"] in {"oai", "free5gc"},
            )
            self.assertEqual(
                entry["needs_srsran_chart"],
                not unsupported and row["ran"] == "srsran",
            )
            self.assertEqual(
                entry["needs_oai_helper"],
                not unsupported and (row["core"] == "oai" or row["ran"] == "oai"),
            )
            self.assertEqual(
                entry["needs_oai_charts"],
                not unsupported and (row["core"] == "oai" or row["ran"] == "oai"),
            )

    def test_backend_and_radio_identity_cannot_be_swapped(self):
        for changes in (
            {"ue_contract": "srsran-software"},
            {"radio_unit": "n320"},
            {"id": "invented"},
        ):
            data = copy.deepcopy(self.matrix)
            data["rows"][0].update(changes)
            with self.assertRaises(ValueError):
                candidates.validate_matrix(data)

    def test_claim_promotion_requires_evidence(self):
        for level in candidates.LEVELS:
            data = copy.deepcopy(self.matrix)
            data["rows"][0]["state"] = level
            data["rows"][0]["evidence"] = []
            with self.assertRaises(ValueError):
                candidates.validate_matrix(data)

    def test_valid_candidates_record_gate12_controller_evidence(self):
        source_sha = "708b6a5c24ea40d5106ae1564910b4f66bbaa5f3"
        hosted_run_url = "https://github.com/nayreed/SynthRAN/actions/runs/37002628867"
        controller_run_url = (
            "https://github.com/nayreed/SynthRAN/actions/runs/37003093094"
        )
        valid = [row for row in self.matrix["rows"] if row["state"] != "unsupported"]
        self.assertEqual(len(valid), 21)
        for row in valid:
            self.assertEqual(row["state"], "controller-qualified")
            self.assertEqual(
                row["evidence"],
                [
                    {
                        "level": "source-qualified",
                        "source_sha": source_sha,
                        "run_url": hosted_run_url,
                    },
                    {
                        "level": "controller-qualified",
                        "source_sha": source_sha,
                        "run_url": controller_run_url,
                    },
                ],
            )

    def test_unsupported_and_deferred_states_require_reasons(self):
        for state in ("unsupported", "deferred"):
            data = copy.deepcopy(self.matrix)
            data["rows"][0].update(state=state, reason="")
            with self.assertRaises(ValidationError):
                candidates.validate_matrix(data)

    def test_physical_ueransim_cannot_be_promoted(self):
        for row in self.matrix["rows"]:
            if row["platform"] == "r2lab" and row["ran"] == "ueransim":
                self.assertEqual(row["state"], "unsupported")
                self.assertEqual(row["required_live_evidence"], "none")
                with self.assertRaisesRegex(ValueError, "cannot drive"):
                    candidates.require_candidate(
                        row["core"], row["ran"], row["platform"], row["radio_unit"]
                    )
        data = copy.deepcopy(self.matrix)
        next(r for r in data["rows"] if r["state"] == "unsupported")["state"] = (
            "declared"
        )
        with self.assertRaisesRegex(ValueError, "cannot drive"):
            candidates.validate_matrix(data)

    def test_software_ue_contracts_match_production_resolver(self):
        for row in self.matrix["rows"]:
            if row["platform"] != "rfsim":
                continue
            contract = self.matrix["ue_contracts"][row["ue_contract"]]
            selected = contract["catalog_profiles"]
            dep = {
                "core": row["core"],
                "ran": row["ran"],
                "platform": "rfsim",
                "network_profile": "default",
                "ues": selected,
                "ue_slices": {name: "slice1" for name in selected},
                "nodes": {"core": "core", "ran": "ran"},
            }
            profile, _ = resolve_network_profile(dep)
            resolved = build_ue_map({"deployment": dep}, profile)
            for index, ue in enumerate(resolved, 1):
                tunnel = ue["tunnel"]
                if "interface" in tunnel:
                    self.assertTrue(
                        interface_satisfies(
                            contract["interface_pattern"], tunnel["interface"], index
                        )
                    )
                else:
                    self.assertEqual(
                        tunnel["interface_pattern"], contract["interface_pattern"]
                    )
                self.assertEqual(tunnel["namespace"], row["core"])

    def test_chart_ueransim_ues_seal_their_nr_cli_identity(self):
        selected = ["uesim01", "uesim02", "uesim03"]
        for core in ("oai", "free5gc", "open5gs"):
            dep = {
                "core": core,
                "ran": "ueransim",
                "platform": "rfsim",
                "network_profile": "default",
                "ues": selected,
                "ue_slices": {name: "slice1" for name in selected},
                "nodes": {"core": "core", "ran": "ran"},
            }
            profile, _ = resolve_network_profile(dep)
            for ue in build_ue_map({"deployment": dep}, profile):
                with self.subTest(core=core, device=ue["device"]):
                    tunnel = ue["tunnel"]
                    if core == "open5gs":
                        self.assertNotIn("identity_cli", tunnel)
                        self.assertNotIn("identity_node", tunnel)
                    else:
                        self.assertEqual(tunnel["identity_cli"], "/ueransim/nr-cli")
                        self.assertEqual(tunnel["identity_node"], f"imsi-{ue['imsi']}")

    def test_ueransim_selectors_name_each_deployed_ue_pod(self):
        selected = ["uesim01", "uesim02", "uesim03"]
        for core in ("oai", "free5gc", "open5gs"):
            dep = {
                "core": core,
                "ran": "ueransim",
                "platform": "rfsim",
                "network_profile": "default",
                "ues": selected,
                "ue_slices": {name: "slice1" for name in selected},
                "nodes": {"core": "core", "ran": "ran"},
            }
            profile, _ = resolve_network_profile(dep)
            resolved = build_ue_map({"deployment": dep}, profile)
            for index, ue in enumerate(resolved, 1):
                with self.subTest(core=core, device=ue["device"]):
                    if core == "open5gs":
                        expected = {"component": "ue", "name": f"ue{index}"}
                    else:
                        release = (
                            "ueransim-uesim01"
                            if core == "oai"
                            else f"ueransim-{ue['device']}"
                        )
                        expected = {
                            "app": "ueransim",
                            "component": "ue",
                            "app.kubernetes.io/instance": release,
                        }
                    self.assertEqual(ue["tunnel"]["pod_labels"], expected)

    def test_physical_profiles_match_catalog_and_production_resolver(self):
        catalog = yaml.safe_load(
            (ROOT / "deployment/group_vars/all/ue_catalog.yaml").read_text()
        )["ues"]
        contract = self.matrix["ue_contracts"]["r2lab-modem"]
        selected = contract["catalog_profiles"]
        self.assertEqual(
            set(selected),
            {name for name, ue in catalog.items() if ue["platform"] == "r2lab"},
        )
        self.assertEqual(
            set(contract["transport_modes"]),
            {catalog[name]["mode"] for name in selected},
        )
        dep = {
            "core": "oai",
            "ran": "oai",
            "platform": "r2lab",
            "network_profile": "default",
            "ues": selected,
            "ue_slices": {name: "slice1" for name in selected},
            "nodes": {"core": "core", "ran": "ran"},
        }
        profile, _ = resolve_network_profile(dep)
        for ue in build_ue_map({"deployment": dep}, profile):
            source = catalog[ue["device"]]
            self.assertEqual(ue["tunnel"]["interface"], contract["interface_pattern"])
            self.assertEqual(ue["tunnel"]["mode"], source["mode"])
            self.assertEqual(ue["tunnel"]["mbim_session"], source.get("mbim_session"))

    def test_invalid_scenario_rejected_before_profile_or_remote_access(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "scenario.yml"
            for core in scenario.SUPPORTED_CORES:
                for radio in scenario.SUPPORTED_R2LAB_RADIOS:
                    source.write_text(
                        yaml.safe_dump(
                            {
                                "deployment": {
                                    "core": core,
                                    "ran": "ueransim",
                                    "platform": "r2lab",
                                    "ru": radio,
                                }
                            }
                        )
                    )
                    with (
                        patch(
                            "subprocess.run",
                            side_effect=AssertionError("remote execution forbidden"),
                        ),
                        patch(
                            "synthran.testbed.scenario._normalize_reservation_policy",
                            side_effect=AssertionError("reservation must not resolve"),
                        ),
                    ):
                        with self.assertRaisesRegex(ValueError, "cannot drive"):
                            scenario.load_scenario(source, deployment_only=True)

    def test_readme_links_to_qualification_authority(self):
        readme = (ROOT / "README.md").read_text()
        self.assertIn("synthran/configs/deployment-matrix.yml", readme)
        self.assertIn("controller-qualified", readme)
        self.assertIn(
            "does not claim protected SOP/software-radio or physical R2Lab qualification",
            readme,
        )


if __name__ == "__main__":
    unittest.main()
