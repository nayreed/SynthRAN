"""Gate-7 zero-reachability proof for the retired campaign surface."""

from pathlib import Path
import unittest

from tools import check_retirement


ROOT = Path(__file__).resolve().parents[1]


class RetirementSurfaceTests(unittest.TestCase):
    def test_current_repository_has_zero_active_reachability(self):
        self.assertEqual(check_retirement.failures(ROOT), [])

    def test_ast_guard_rejects_retired_import_forms(self):
        retired_leaf = "experiments"
        module = "synthran." + retired_leaf
        source = "\n".join(
            (
                "import " + module,
                "from synthran import " + retired_leaf,
            )
        )
        failures = check_retirement._retired_import_failures("sample.py", source)
        self.assertEqual(len(failures), 2)

    def test_cli_exposes_only_permanent_product_areas_at_top_level(self):
        self.assertEqual(check_retirement._cli_failures(ROOT), [])

    def test_package_workflow_docs_and_forward_authority_are_clean(self):
        self.assertEqual(check_retirement._package_failures(ROOT), [])
        self.assertEqual(check_retirement._workflow_failures(ROOT), [])
        self.assertEqual(check_retirement._active_doc_failures(ROOT), [])
        self.assertEqual(check_retirement._forward_authority_failures(ROOT), [])

    def test_execution_does_not_use_sensor_gateway_as_cellular_authority(self):
        self.assertEqual(check_retirement._gateway_boundary_failures(ROOT), [])


if __name__ == "__main__":
    unittest.main()
