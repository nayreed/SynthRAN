"""Persist workload-to-accepted-deployment reader identity."""

import json
from pathlib import Path
from synthran.composition.readers import (
    cellular_reader_intent,
    resolve_cellular_readers_for_deployment,
)


def write_resolved_readers(
    run: Path,
    scenario: dict,
    attachment: dict,
) -> Path | None:
    intent = cellular_reader_intent(scenario)
    if intent is None:
        return None

    readers_path = run / "model/ambient_iot/readers.json"
    if not readers_path.is_file():
        raise FileNotFoundError("composed workload has no Ambient-IoT reader inventory")
    reader_document = json.loads(readers_path.read_text(encoding="utf-8"))
    readers = reader_document.get("readers")
    if reader_document.get("schema_version") != 1 or not isinstance(readers, list):
        raise ValueError("Ambient-IoT reader inventory is malformed")

    resolved = resolve_cellular_readers_for_deployment(
        readers,
        scenario,
        attachment["deployment"],
        deployment_hash=attachment["deployment_hash"],
    )
    if resolved is None:
        raise ValueError(
            "cellular reader composition unexpectedly resolved to legacy mode"
        )

    manifest = json.loads(
        (run / "model/source-manifest.json").read_text(encoding="utf-8")
    )
    if manifest.get("schema_version") != 2:
        raise ValueError("composed workload must use workload manifest schema v2")
    manifest_mapping = manifest.get("reader_ues")
    resolved_mapping = {
        item["reader_id"]: item["cellular"]["ue"]["device"]
        for item in resolved["readers"]
    }
    if manifest_mapping != resolved_mapping:
        raise ValueError(
            "resolved cellular reader mapping differs from the prepared workload"
        )

    path = run / "resolved-cellular-readers.json"
    path.write_text(
        json.dumps(resolved, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path
