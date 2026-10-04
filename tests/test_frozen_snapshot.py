"""The integrated Amber model and Ambient-IoT snapshot stays byte-identical."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "docs/architecture/frozen-snapshot.json"
# Changing the accepted snapshot requires editing both the manifest and this digest.
MANIFEST_SHA256 = "c9cb5b3e65d62c5610327dd2f86c8e3d7c1c56a7e535e6b38f880a23c1ac1e5c"


def _manifest() -> dict:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def _files_on_disk(prefixes: list[str]) -> set[str]:
    found: set[str] = set()
    for prefix in prefixes:
        for path in (ROOT / prefix).rglob("*"):
            relative = path.relative_to(ROOT)
            if "__pycache__" in relative.parts or not path.is_file():
                continue
            found.add(relative.as_posix())
    return found


class FrozenSnapshotTests(unittest.TestCase):
    def test_manifest_is_the_accepted_baseline(self) -> None:
        self.assertEqual(
            hashlib.sha256(MANIFEST.read_bytes()).hexdigest(),
            MANIFEST_SHA256,
            "the frozen snapshot manifest was regenerated or edited",
        )
        manifest = _manifest()
        self.assertEqual(manifest["schema_version"], 1)
        self.assertEqual(
            manifest["prefixes"], ["synthran/ambient_iot/", "synthran/model/"]
        )
        self.assertEqual(len(manifest["files"]), 26)
        self.assertTrue(
            all(
                name.startswith(tuple(manifest["prefixes"]))
                for name in manifest["files"]
            )
        )

    def test_frozen_file_set_is_unchanged(self) -> None:
        manifest = _manifest()
        expected = set(manifest["files"])
        on_disk = _files_on_disk(manifest["prefixes"])
        self.assertEqual(
            on_disk,
            expected,
            {
                "added": sorted(on_disk - expected),
                "missing": sorted(expected - on_disk),
            },
        )
        tracked = set(
            subprocess.run(
                ["git", "ls-files", "--", *manifest["prefixes"]],
                cwd=ROOT,
                check=True,
                capture_output=True,
                text=True,
            ).stdout.split()
        )
        self.assertEqual(tracked, expected)

    def test_frozen_file_bytes_are_unchanged(self) -> None:
        changed = sorted(
            name
            for name, digest in _manifest()["files"].items()
            if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != digest
        )
        self.assertEqual(changed, [], "frozen files changed")

    def test_origin_record_stays_separate_from_the_snapshot(self) -> None:
        manifest = _manifest()
        origin = json.loads(
            (ROOT / manifest["origin_record"]).read_text(encoding="utf-8")
        )
        self.assertEqual(origin["imported_commit"], manifest["origin_commit"])
        self.assertEqual(origin["derived_path"], "synthran/model/")
        self.assertNotIn("files", origin)

    def test_frozen_scenario_import_path_is_the_testbed_scenario(self) -> None:
        # synthran.ambient_iot.scenario imports synthran.scenario and cannot
        # change, so that path must stay the testbed scenario module itself.
        import synthran.scenario
        from synthran.testbed import scenario

        self.assertIs(synthran.scenario, scenario)
        source = (ROOT / "synthran/ambient_iot/scenario.py").read_text(encoding="utf-8")
        self.assertIn("from synthran.scenario import load_scenario", source)


if __name__ == "__main__":
    unittest.main()
