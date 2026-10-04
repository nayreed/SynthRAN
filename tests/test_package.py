"""Built archive boundaries, independent of editable package discovery."""

from configparser import ConfigParser
from email.parser import BytesParser
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tomllib
import zipfile

import pytest

ROOT = Path(__file__).resolve().parents[1]
LICENSES = ("LICENSE", "third_party/NOTICE.md", "third_party/amber/LICENSE")


def assert_package_payload(payload, expected):
    package = {
        name: data for name, data in payload.items() if name.startswith("synthran/")
    }
    assert set(package) == set(expected), {
        "missing": sorted(set(expected) - set(package)),
        "unexpected": sorted(set(package) - set(expected)),
    }
    for name, data in expected.items():
        assert package[name] == data, f"package bytes differ: {name}"


def assert_wheel_payload(payload, expected, metadata_dir):
    assert_package_payload(payload, expected)
    metadata_files = {
        "METADATA",
        "WHEEL",
        "RECORD",
        "entry_points.txt",
        "top_level.txt",
    }
    allowed = set(expected) | {f"{metadata_dir}/{name}" for name in metadata_files}
    allowed |= {f"{metadata_dir}/licenses/{name}" for name in LICENSES}
    assert set(payload) == allowed, (
        f"unexpected/missing wheel payload: {set(payload) ^ allowed}"
    )


def test_archive_boundary_rejects_missing_resource():
    with pytest.raises(AssertionError, match="missing"):
        assert_package_payload({}, {"synthran/configs/deployment-matrix.yml": b"rows"})


def test_archive_boundary_rejects_deployment_leak():
    metadata_dir = "synthran.dist-info"
    payload = {
        f"{metadata_dir}/{name}": b""
        for name in (
            "METADATA",
            "WHEEL",
            "RECORD",
            "entry_points.txt",
            "top_level.txt",
        )
    }
    payload.update({f"{metadata_dir}/licenses/{name}": b"" for name in LICENSES})
    assert_wheel_payload(payload, {}, metadata_dir)
    payload["deployment/playbooks/network.yml"] = b"unexpected"
    with pytest.raises(AssertionError, match="wheel payload"):
        assert_wheel_payload(payload, {}, metadata_dir)


def test_archive_boundary_rejects_untracked_module_and_changed_bytes():
    with pytest.raises(AssertionError, match="unexpected"):
        assert_package_payload({"synthran/untracked.py": b"untracked"}, {})
    with pytest.raises(AssertionError, match="bytes differ"):
        assert_package_payload(
            {"synthran/cli.py": b"stale"}, {"synthran/cli.py": b"current"}
        )


def test_built_archives_match_tracked_runtime():
    directory = os.environ.get("SYNTHRAN_PACKAGE_DIST")
    if not directory:
        pytest.skip("built archives are qualified by nox -s package")
    dist = Path(directory)
    wheels, sdists = list(dist.glob("*.whl")), list(dist.glob("*.tar.gz"))
    assert len(wheels) == len(sdists) == 1
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    version = project["version"]
    tracked = (
        subprocess.check_output(["git", "ls-files", "-z", "--", "synthran"], cwd=ROOT)
        .decode()
        .split("\0")
    )
    expected = {name: (ROOT / name).read_bytes() for name in tracked if name}
    assert expected
    with zipfile.ZipFile(wheels[0]) as archive:
        names = archive.namelist()
        assert len(names) == len(set(names)), "duplicate wheel entries"
        wheel = {name: archive.read(name) for name in names}
    metadata_dir = f"synthran-{version}.dist-info"
    assert_wheel_payload(wheel, expected, metadata_dir)
    metadata = BytesParser().parsebytes(wheel[f"{metadata_dir}/METADATA"])
    assert metadata["Name"] == "synthran"
    assert metadata["Version"] == version
    assert metadata["Requires-Python"] == project["requires-python"]
    assert set(metadata.get_all("License-File")) == set(LICENSES)
    assert set(metadata.get_all("Provides-Extra")) == set(
        project["optional-dependencies"]
    )
    entrypoints = ConfigParser()
    entrypoints.read_string(wheel[f"{metadata_dir}/entry_points.txt"].decode())
    assert dict(entrypoints["console_scripts"]) == project["scripts"]
    with tarfile.open(sdists[0], "r:gz") as archive:
        members = [member for member in archive.getmembers() if member.isfile()]
        prefix = f"synthran-{version}/"
        assert all(member.name.startswith(prefix) for member in members)
        assert len(members) == len({member.name for member in members})
        sdist = {
            member.name.removeprefix(prefix): archive.extractfile(member).read()
            for member in members
        }
    assert_package_payload(sdist, expected)
    sdist_metadata = {
        "PKG-INFO",
        "MANIFEST.in",
        "README.md",
        "pyproject.toml",
        "setup.cfg",
    }
    sdist_metadata |= {
        f"synthran.egg-info/{name}"
        for name in (
            "PKG-INFO",
            "SOURCES.txt",
            "dependency_links.txt",
            "entry_points.txt",
            "requires.txt",
            "top_level.txt",
        )
    }
    assert set(sdist) == set(expected) | set(LICENSES) | sdist_metadata
    for name in LICENSES:
        assert sdist[name] == (ROOT / name).read_bytes()
        assert wheel[f"{metadata_dir}/licenses/{name}"] == (ROOT / name).read_bytes()
    evidence = {
        "source_sha": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
        ).strip(),
        "package_file_count": len(expected),
        "package_files": {
            name: hashlib.sha256(data).hexdigest()
            for name, data in sorted(expected.items())
        },
        "archives": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in wheels + sdists
        },
    }
    (dist / "manifest.json").write_text(json.dumps(evidence, indent=2) + "\n")
