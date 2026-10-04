#!/usr/bin/env python3
"""Write the provenance manifest and checksums for one release.

The release is refused unless a successful push CI run exists on the exact
source SHA. Qualification evidence is recorded when an artifact named for that
SHA exists; the release profile requires source CI only, so the manifest states
exactly which qualification layers have retained evidence.
"""

from __future__ import annotations

import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import sys
import tomllib
from typing import Any, Callable
import urllib.parse
import urllib.request

import yaml

ROOT = Path(__file__).resolve().parents[1]
MATRIX = ROOT / "synthran/configs/deployment-matrix.yml"
SCHEMA = "synthran/release-provenance/v1"
ATTESTATION = (
    "SHA-256 manifest and checksums; GitHub artifact attestations are not "
    "available for private personally owned repositories"
)

Fetch = Callable[[str], dict[str, Any]]


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def matrix_record(path: Path = MATRIX) -> dict[str, Any]:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    states = collections.Counter(str(row["state"]) for row in document["rows"])
    return {
        "path": str(path.relative_to(ROOT)),
        "sha256": sha256(path),
        "schema_version": document["schema_version"],
        "rows": len(document["rows"]),
        "states": dict(sorted(states.items())),
    }


def github_fetch(repository: str, token: str) -> Fetch:
    def fetch(path: str) -> dict[str, Any]:
        request = urllib.request.Request(
            f"https://api.github.com/repos/{repository}/{path}",
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28",
            },
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    return fetch


def source_ci(fetch: Fetch, sha: str) -> dict[str, Any]:
    query = urllib.parse.urlencode(
        {"head_sha": sha, "status": "success", "event": "push", "per_page": 100}
    )
    runs = fetch(f"actions/workflows/ci.yml/runs?{query}")["workflow_runs"]
    matching = [run for run in runs if run.get("head_sha") == sha]
    if not matching:
        raise SystemExit(f"no successful push CI run exists for {sha}")
    run = max(matching, key=lambda item: item["run_number"])
    return {"run_id": run["id"], "url": run["html_url"]}


def qualification_evidence(fetch: Fetch, sha: str) -> dict[str, list[dict]]:
    names = {
        "controller": [f"controller-qualification-{sha}"],
        "software": [f"software-qualification-{sha}-qualification"],
        "physical": [
            f"physical-qualification-{sha}-{radio}-qualification"
            for radio in ("n300", "n320")
        ],
    }
    evidence: dict[str, list[dict]] = {}
    for layer, artifact_names in names.items():
        evidence[layer] = []
        for name in artifact_names:
            query = urllib.parse.urlencode({"name": name, "per_page": 100})
            for artifact in fetch(f"actions/artifacts?{query}")["artifacts"]:
                evidence[layer].append(
                    {
                        "artifact": name,
                        "artifact_id": artifact["id"],
                        "run_id": artifact["workflow_run"]["id"],
                        "expired": artifact["expired"],
                    }
                )
    return evidence


def build_manifest(
    *,
    sha: str,
    version: str,
    dist: Path,
    requirements: Path,
    sbom: Path,
    ci: dict[str, Any],
    qualification: dict[str, list[dict]],
) -> dict[str, Any]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    if project["project"]["version"] != version:
        raise SystemExit(
            f"release version {version} does not match pyproject version "
            f"{project['project']['version']}"
        )
    packages = sorted([*dist.glob("*.whl"), *dist.glob("*.tar.gz")])
    if len(packages) != 2:
        raise SystemExit(f"expected one wheel and one sdist in {dist}")
    return {
        "schema": SCHEMA,
        "version": version,
        "source_sha": sha,
        "matrix": matrix_record(),
        "dependencies": {
            "pyproject_sha256": sha256(ROOT / "pyproject.toml"),
            "frozen": [
                line
                for line in requirements.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ],
        },
        "packages": [
            {"file": path.name, "sha256": sha256(path), "bytes": path.stat().st_size}
            for path in packages
        ],
        "oci": "not-applicable: SynthRAN builds no container image",
        "sbom": {"file": sbom.name, "format": "CycloneDX", "sha256": sha256(sbom)},
        "attestation": ATTESTATION,
        "ci_run": ci,
        "qualification": qualification,
    }


def write_release(output: Path, manifest: dict[str, Any], files: list[Path]) -> None:
    output.mkdir(parents=True, exist_ok=True)
    provenance = output / "release-provenance.json"
    provenance.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    checksums = [*files, provenance]
    (output / "SHA256SUMS").write_text(
        "".join(f"{sha256(path)}  {path.name}\n" for path in checksums),
        encoding="utf-8",
    )


def _request(url: str, token: str, *, data: bytes, content_type: str) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=data,
        method="POST",
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "Content-Type": content_type,
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with urllib.request.urlopen(request, timeout=120) as response:
        return json.load(response)


def publish(
    repository: str, token: str, manifest: dict[str, Any], assets: list[Path]
) -> str:
    """Create the v<version> release on the exact source SHA and attach assets."""
    version = manifest["version"]
    layers = [layer for layer, records in manifest["qualification"].items() if records]
    notes = (
        f"Source `{manifest['source_sha']}`, CI run {manifest['ci_run']['url']}.\n\n"
        f"Matrix states: {json.dumps(manifest['matrix']['states'])}.\n\n"
        "Qualification evidence retained for this SHA: "
        f"{', '.join(layers) if layers else 'none'}. "
        "See release-provenance.json for the full record.\n"
    )
    release = _request(
        f"https://api.github.com/repos/{repository}/releases",
        token,
        data=json.dumps(
            {
                "tag_name": f"v{version}",
                "target_commitish": manifest["source_sha"],
                "name": f"SynthRAN {version}",
                "body": notes,
            }
        ).encode(),
        content_type="application/json",
    )
    for asset in assets:
        name = urllib.parse.quote(asset.name)
        _request(
            f"https://uploads.github.com/repos/{repository}/releases/"
            f"{release['id']}/assets?name={name}",
            token,
            data=asset.read_bytes(),
            content_type="application/octet-stream",
        )
    return str(release["html_url"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--dist", type=Path, required=True)
    parser.add_argument("--requirements", type=Path, required=True)
    parser.add_argument("--sbom", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--publish", action="store_true")
    args = parser.parse_args(argv)
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("GH_TOKEN", "")
    if not repository or not token:
        raise SystemExit("GITHUB_REPOSITORY and GH_TOKEN are required")
    fetch = github_fetch(repository, token)
    manifest = build_manifest(
        sha=args.sha,
        version=args.version,
        dist=args.dist,
        requirements=args.requirements,
        sbom=args.sbom,
        ci=source_ci(fetch, args.sha),
        qualification=qualification_evidence(fetch, args.sha),
    )
    files = sorted([*args.dist.glob("*.whl"), *args.dist.glob("*.tar.gz"), args.sbom])
    write_release(args.output, manifest, files)
    json.dump(manifest, sys.stdout, indent=2, sort_keys=True)
    print()
    if args.publish:
        assets = [
            *files,
            args.output / "release-provenance.json",
            args.output / "SHA256SUMS",
        ]
        print(f"Published {publish(repository, token, manifest, assets)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
