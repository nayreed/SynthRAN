"""Run with the clean installed-wheel interpreter, never through checkout imports."""

import csv
from datetime import datetime, timedelta, timezone
import hashlib
import importlib
from importlib import metadata, resources
import json
from pathlib import Path
import pkgutil
import subprocess
import sys

import synthran
from synthran.cli import parser
from synthran.testbed.candidates import load_matrix


mode, output = sys.argv[1:]
prefix = Path(sys.prefix).resolve()
origin = Path(synthran.__file__).resolve()
assert origin.is_relative_to(prefix), (origin, prefix)
assert not prefix.is_relative_to(Path(__file__).resolve().parents[2])
assert not any(
    Path(item).resolve() == Path(__file__).resolve().parents[2]
    for item in sys.path
    if item
)
assert parser().prog == "synthran"
assert len(load_matrix()["rows"]) == 27
package = resources.files("synthran")
for name in (
    "configs/reference.yml",
    "configs/deployment-matrix.schema.json",
    "execution/ansible/playbooks/prepare.yml",
    "execution/ansible/roles/reader_service/tasks/physical.yml",
    "services/ansible/roles/mqtt_service/tasks/main.yml",
    "ambient_iot/examples/base.yml",
):
    assert package.joinpath(name).read_text().strip(), name
with package.joinpath("data/stable.csv").open() as handle:
    assert len(list(csv.reader(handle))) > 1
modules = ["synthran", "synthran.cli", "synthran.qualification"]
if mode == "extras":
    modules = [
        item.name for item in pkgutil.walk_packages(synthran.__path__, "synthran.")
    ]
    for name in modules:
        module = importlib.import_module(name)
        assert Path(module.__file__).resolve().is_relative_to(prefix), name
    # Outside a checkout, checkout-only operations fail when they run and name
    # what needed the checkout; portable commands keep working.
    from synthran.core.paths import checkout_root
    from synthran.testbed.reservation.pos import state_path

    for operation, purpose in (
        (lambda: checkout_root("a checkout operation"), "a checkout operation"),
        (state_path, "the POS reservation state"),
    ):
        try:
            operation()
        except FileNotFoundError as error:
            assert str(error).startswith(
                f"{purpose} requires a SynthRAN source checkout"
            ), error
        else:
            raise AssertionError(f"{purpose} resolved a checkout outside one")
    inventory = subprocess.run(
        [sys.executable, "-I", "-m", "synthran.testbed.inventory", "a.yml", "run"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert inventory.returncode == 1, inventory
    assert inventory.stderr.startswith(
        "synthran testbed inventory: error: rendering the deployment inventory "
        "requires a SynthRAN source checkout"
    ), inventory.stderr
    assert not Path("run").exists()
    matrix = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "synthran.qualification.matrix",
            "--row-id",
            "oai-oai-rfsim",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(matrix.stdout)["id"] == "oai-oai-rfsim", matrix.stdout
    # The packaged reference model runs and validates from here.
    reference = Path(origin).parent / "configs/reference.yml"
    synthran_command = [sys.executable, "-I", "-m", "synthran"]
    subprocess.run(
        [
            *synthran_command,
            "model",
            "run",
            "--config",
            str(reference),
            "--output",
            "model",
        ],
        capture_output=True,
        check=True,
    )
    validated = subprocess.run(
        [*synthran_command, "workload", "validate", "--source", "model"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert json.loads(validated.stdout)["event_count"] > 0, validated.stdout
    # Reconcile that workload against publisher and collector records that
    # deliver every event, as a live run records them.
    start = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
    events = [
        json.loads(line)
        for line in Path("model/events.jsonl").read_text(encoding="utf-8").splitlines()
        if line
    ]
    with (
        open("publisher.jsonl", "w", encoding="utf-8") as published,
        open("broker.jsonl", "w", encoding="utf-8") as received,
    ):
        for event in events:
            sent = start + timedelta(seconds=event["time_offset_s"])
            published.write(
                json.dumps(
                    {
                        "record_type": "publish",
                        "event_id": event["event_id"],
                        "device": event["device"],
                        "accepted": True,
                        "planned_utc": sent.isoformat(),
                        "sent_utc": sent.isoformat(),
                        "release_error_s": 0.0,
                    }
                )
                + "\n"
            )
            received.write(
                json.dumps(
                    {
                        "record_type": "receipt",
                        "event_id": event["event_id"],
                        "device": event["device"],
                        "topic": event["topic"],
                        "payload_sha256": hashlib.sha256(
                            event["payload"].encode()
                        ).hexdigest(),
                        "received_utc": (sent + timedelta(seconds=0.02)).isoformat(),
                    }
                )
                + "\n"
            )
    subprocess.run(
        [
            *synthran_command,
            "results",
            "reconcile",
            "--expected",
            "model/events.jsonl",
            "--publisher",
            "publisher.jsonl",
            "--broker",
            "broker.jsonl",
        ],
        capture_output=True,
        check=True,
    )
    delivery = json.loads(Path("summary.json").read_text(encoding="utf-8"))["five_g"]
    assert delivery["input"] == delivery["received"] == len(events), delivery
    assert delivery["receipt_integrity_mismatch_event_ids"] == [], delivery
else:
    installed = {dist.metadata["Name"].lower() for dist in metadata.distributions()}
    assert not installed & {"pytest", "build", "twine", "numpy", "ansible-core"}, (
        installed
    )
Path(output, f"installed-{mode}.json").write_text(
    json.dumps(
        {
            "mode": mode,
            "python": sys.version,
            "package_origin": str(origin),
            "modules": modules,
            "matrix_rows": 27,
        },
        indent=2,
    )
    + "\n"
)
print(
    f"Installed {mode} smoke passed: {len(modules)} modules; packaged resources readable"
)
