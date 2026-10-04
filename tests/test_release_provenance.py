"""Release provenance: CI gate, qualification references, manifest and checksums."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tomllib

import pytest

ROOT = Path(__file__).resolve().parents[1]
SHA = "a" * 40


def _tool():
    spec = importlib.util.spec_from_file_location(
        "release_provenance", ROOT / "tools/release_provenance.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]


def _fetch(runs=(), artifacts=None):
    artifacts = artifacts or {}

    def fetch(path: str) -> dict:
        if path.startswith("actions/workflows/ci.yml/runs?"):
            return {"workflow_runs": list(runs)}
        if path.startswith("actions/artifacts?"):
            name = path.split("name=", 1)[1].split("&", 1)[0]
            return {"artifacts": artifacts.get(name, [])}
        raise AssertionError(path)

    return fetch


def _inputs(tmp_path: Path):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / f"synthran-{_version()}-py3-none-any.whl").write_bytes(b"wheel")
    (dist / f"synthran-{_version()}.tar.gz").write_bytes(b"sdist")
    requirements = tmp_path / "frozen.txt"
    requirements.write_text("PyYAML==6.0.3\njsonschema==4.26.0\n", encoding="utf-8")
    sbom = tmp_path / "sbom.cdx.json"
    sbom.write_text("{}", encoding="utf-8")
    return dist, requirements, sbom


def test_release_requires_successful_push_ci_on_the_exact_sha():
    tool = _tool()
    with pytest.raises(SystemExit, match="no successful push CI"):
        tool.source_ci(_fetch([{"head_sha": "b" * 40, "run_number": 1}]), SHA)
    runs = [
        {"head_sha": SHA, "run_number": 3, "id": 30, "html_url": "u3"},
        {"head_sha": SHA, "run_number": 7, "id": 70, "html_url": "u7"},
    ]
    assert tool.source_ci(_fetch(runs), SHA) == {"run_id": 70, "url": "u7"}


def test_qualification_evidence_is_recorded_per_layer():
    artifact = {"id": 5, "workflow_run": {"id": 9}, "expired": False}
    evidence = _tool().qualification_evidence(
        _fetch(artifacts={f"controller-qualification-{SHA}": [artifact]}), SHA
    )
    assert evidence == {
        "controller": [
            {
                "artifact": f"controller-qualification-{SHA}",
                "artifact_id": 5,
                "run_id": 9,
                "expired": False,
            }
        ],
        "software": [],
        "physical": [],
    }


def test_manifest_records_source_matrix_dependencies_and_packages(tmp_path):
    tool = _tool()
    dist, requirements, sbom = _inputs(tmp_path)
    manifest = tool.build_manifest(
        sha=SHA,
        version=_version(),
        dist=dist,
        requirements=requirements,
        sbom=sbom,
        ci={"run_id": 1, "url": "u"},
        qualification={"controller": [], "software": [], "physical": []},
    )
    assert manifest["source_sha"] == SHA
    assert manifest["matrix"]["rows"] == 27
    assert manifest["matrix"]["sha256"] == tool.sha256(tool.MATRIX)
    assert manifest["dependencies"]["frozen"] == [
        "PyYAML==6.0.3",
        "jsonschema==4.26.0",
    ]
    assert [package["file"] for package in manifest["packages"]] == sorted(
        path.name for path in dist.iterdir()
    )
    assert manifest["oci"].startswith("not-applicable")

    output = tmp_path / "release"
    files = sorted([*dist.iterdir(), sbom])
    tool.write_release(output, manifest, files)
    written = json.loads((output / "release-provenance.json").read_text())
    assert written == manifest
    sums = (output / "SHA256SUMS").read_text().splitlines()
    assert [line.split("  ")[1] for line in sums] == [
        *(path.name for path in files),
        "release-provenance.json",
    ]
    assert sums[0].split("  ")[0] == tool.sha256(files[0])


def test_release_version_must_match_the_project(tmp_path):
    dist, requirements, sbom = _inputs(tmp_path)
    with pytest.raises(SystemExit, match="does not match pyproject"):
        _tool().build_manifest(
            sha=SHA,
            version="99.0.0",
            dist=dist,
            requirements=requirements,
            sbom=sbom,
            ci={},
            qualification={},
        )


def test_release_needs_exactly_one_wheel_and_one_sdist(tmp_path):
    dist, requirements, sbom = _inputs(tmp_path)
    next(dist.glob("*.whl")).unlink()
    with pytest.raises(SystemExit, match="one wheel and one sdist"):
        _tool().build_manifest(
            sha=SHA,
            version=_version(),
            dist=dist,
            requirements=requirements,
            sbom=sbom,
            ci={},
            qualification={},
        )
