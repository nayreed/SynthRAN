"""Gate-7 positive proof that permanent entrypoints replace campaign execution."""

from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest

import yaml

from synthran import cli
from synthran.composition.readers import CELLULAR_READER_MODE
from synthran.workload.bundle import validate_bundle
from test_ambient_iot import scenario


class Gate7ReplacementTests(unittest.TestCase):
    def test_model_cli_produces_reader_attributed_bundle_without_gateway_authority(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / "scenario.yml"
            output = root / "model"
            requested = scenario()
            config.write_text(
                yaml.safe_dump(requested, sort_keys=False),
                encoding="utf-8",
            )

            with redirect_stdout(io.StringIO()):
                cli.main(
                    [
                        "model",
                        "run",
                        "--config",
                        str(config),
                        "--output",
                        str(output),
                    ]
                )

            manifest = validate_bundle(output)
            events = [
                json.loads(line)
                for line in (output / "events.jsonl").read_text(encoding="utf-8").splitlines()
                if line
            ]
            observations = [
                json.loads(line)
                for line in (
                    output / "ambient_iot" / "decoded-observations.jsonl"
                ).read_text(encoding="utf-8").splitlines()
                if line
            ]

            self.assertTrue(events)
            self.assertTrue(observations)
            self.assertEqual(manifest["composition_mode"], CELLULAR_READER_MODE)
            self.assertEqual(
                manifest["reader_ues"],
                {"reader-0": requested["deployment"]["ues"][0]},
            )
            self.assertTrue(all(event["reader_id"] == "reader-0" for event in events))
            self.assertTrue(all("gateway" not in event for event in events))
            self.assertTrue(
                all(
                    event["cellular"]
                    == {
                        "ue": requested["deployment"]["ues"][0],
                        "binding_authority": "reader_composition_intent",
                    }
                    for event in events
                )
            )
            self.assertTrue(
                all(row["reader_id"] == "reader-0" for row in observations)
            )
            self.assertTrue(
                all("gateway" not in row for row in observations)
            )


if __name__ == "__main__":
    unittest.main()
