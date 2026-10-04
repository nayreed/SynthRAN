"""Archive lifecycle contracts: export, verification and campaign archives."""

from __future__ import annotations

import hashlib
import json
import os

import pytest

from synthran.results import archive


def test_archive_lifecycle_success_and_failure(tmp_path, monkeypatch):
    settings = {
        "enabled": True,
        "backend": "s3",
        "alias": "slices",
        "bucket": "research-bucket",
        "prefix": "SynthRAN/evidence",
        "remote_verify": True,
    }

    root = tmp_path / "run"
    root.mkdir()
    science = root / "result.txt"
    science.write_text("scientific evidence\n", encoding="utf-8")
    calls = {}

    monkeypatch.setattr(archive, "_mc_binary", lambda: "fake-mc")

    def put(mc, local, remote, expected):
        assert mc == "fake-mc"
        assert archive._sha256(local) == expected
        calls[remote] = expected

    monkeypatch.setattr(archive, "_put_immutable", put)
    result = archive.archive_directory(
        root,
        settings=settings,
        collection_id="platform-ci",
        archive_kind="run",
        archive_id="run-ci",
        phase="confirmation",
        source_revision="deadbeef",
        remote_suffix="runs/run-ci",
    )

    assert result["archive_status"] == "VERIFIED"
    assert (root / "_ARCHIVED.json").is_file()
    manifest = json.loads((root / "archive-manifest.json").read_text(encoding="utf-8"))
    assert manifest["files"]["result.txt"]["sha256"] == archive._sha256(science)
    assert not any("credential" in key.lower() for key in manifest)
    assert any(path.endswith("/_ARCHIVED.json") for path in calls)

    failed = tmp_path / "failed"
    failed.mkdir()
    retained = failed / "result.txt"
    retained.write_text("retain me\n", encoding="utf-8")
    original = archive._sha256(retained)

    def fail_put(*args, **kwargs):
        raise archive.ArchiveError("object store offline")

    monkeypatch.setattr(archive, "_put_immutable", fail_put)
    with pytest.raises(archive.ArchiveError, match="object store offline"):
        archive.archive_directory(
            failed,
            settings=settings,
            collection_id="platform-ci",
            archive_kind="run",
            archive_id="run-failed",
            phase="confirmation",
            source_revision="deadbeef",
            remote_suffix="runs/run-failed",
        )

    status = json.loads((failed / "archive-status.json").read_text(encoding="utf-8"))
    assert status["archive_status"] == "FAILED"
    assert archive._sha256(retained) == original
    assert not (failed / "_ARCHIVED.json").exists()


FAKE_MC = '''#!{python}
"""Object store stand-in for the MinIO client commands archival uses."""
import os, shutil, sys
from pathlib import Path

store = Path(os.environ["FAKE_MC_STORE"])
with open(os.environ["FAKE_MC_LOG"], "a", encoding="utf-8") as log:
    log.write(" ".join(sys.argv[1:]) + "\\n")
command, *arguments = sys.argv[1:]
if command == "cat":
    target = store / arguments[0]
    if not target.is_file():
        sys.stderr.write("mc: <ERROR> Object does not exist.\\n")
        sys.exit(1)
    sys.stdout.buffer.write(target.read_bytes())
elif command == "cp":
    local, remote = arguments
    failing = os.environ.get("FAKE_MC_FAIL_ON")
    if failing and remote.endswith(failing):
        sys.stderr.write("mc: <ERROR> object store offline\\n")
        sys.exit(1)
    target = store / remote
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(local, target)
else:
    sys.exit(2)
'''

SETTINGS = {
    "enabled": True,
    "backend": "s3",
    "alias": "slices",
    "bucket": "research-bucket",
    "prefix": "SynthRAN/evidence",
    "remote_verify": True,
}
REMOTE = "slices/research-bucket/SynthRAN/evidence/platform-ci/runs/run-ci"


@pytest.fixture
def object_store(tmp_path, monkeypatch):
    import sys

    binary = tmp_path / "bin"
    binary.mkdir()
    mc = binary / "mc"
    mc.write_text(FAKE_MC.replace("{python}", sys.executable), encoding="utf-8")
    mc.chmod(0o755)
    store = tmp_path / "store"
    store.mkdir()
    log = tmp_path / "mc.log"
    log.touch()
    monkeypatch.setenv("PATH", f"{binary}:{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_MC_STORE", str(store))
    monkeypatch.setenv("FAKE_MC_LOG", str(log))
    monkeypatch.delenv("FAKE_MC_FAIL_ON", raising=False)
    return store, log


def _evidence(root):
    root.mkdir()
    (root / "result.txt").write_text("scientific evidence\n", encoding="utf-8")
    (root / "nested").mkdir()
    (root / "nested/data.json").write_text('{"value": 1}\n', encoding="utf-8")
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def _archive(root):
    return archive.archive_directory(
        root,
        settings=SETTINGS,
        collection_id="platform-ci",
        archive_kind="run",
        archive_id="run-ci",
        phase="lifecycle",
        source_revision="deadbeef",
        remote_suffix="runs/run-ci",
    )


def _copies(log):
    return [
        line.split()[2].removeprefix(REMOTE + "/")
        for line in log.read_text(encoding="utf-8").splitlines()
        if line.startswith("cp ")
    ]


def test_archive_uploads_every_file_before_the_verified_marker(tmp_path, object_store):
    store, log = object_store
    root = tmp_path / "run"
    original = _evidence(root)

    result = _archive(root)

    assert result["archive_status"] == "VERIFIED"
    assert result["files_verified"] == 2
    assert _copies(log) == [
        "nested/data.json",
        "result.txt",
        "archive-manifest.json",
        "_ARCHIVED.json",
    ]
    for name, data in original.items():
        assert (store / REMOTE / name).read_bytes() == data
        assert (root / name).read_bytes() == data
    manifest = (root / "archive-manifest.json").read_bytes()
    assert (store / REMOTE / "archive-manifest.json").read_bytes() == manifest
    marker = json.loads((root / "_ARCHIVED.json").read_text(encoding="utf-8"))
    assert marker["manifest_sha256"] == hashlib.sha256(manifest).hexdigest()
    assert (store / REMOTE / "_ARCHIVED.json").read_bytes() == (
        root / "_ARCHIVED.json"
    ).read_bytes()
    status = json.loads((root / "archive-status.json").read_text(encoding="utf-8"))
    assert status["archive_status"] == "VERIFIED"
    assert not (store / REMOTE / "archive-status.json").exists()


def test_archive_refuses_to_overwrite_different_remote_evidence(tmp_path, object_store):
    store, log = object_store
    root = tmp_path / "run"
    original = _evidence(root)
    existing = store / REMOTE / "result.txt"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"different evidence\n")

    with pytest.raises(archive.ArchiveError, match="refusing to overwrite"):
        _archive(root)

    assert existing.read_bytes() == b"different evidence\n"
    assert "result.txt" not in _copies(log)
    assert not (root / "_ARCHIVED.json").exists()
    assert not (store / REMOTE / "_ARCHIVED.json").exists()
    status = json.loads((root / "archive-status.json").read_text(encoding="utf-8"))
    assert status["archive_status"] == "FAILED"
    assert "refusing to overwrite" in status["error"]
    for name, data in original.items():
        assert (root / name).read_bytes() == data


def test_archive_retry_reuses_verified_objects_without_rerunning(
    tmp_path, object_store, monkeypatch
):
    store, log = object_store
    root = tmp_path / "run"
    original = _evidence(root)

    monkeypatch.setenv("FAKE_MC_FAIL_ON", "archive-manifest.json")
    with pytest.raises(archive.ArchiveError, match="object store offline"):
        _archive(root)
    assert not (root / "_ARCHIVED.json").exists()
    assert not (store / REMOTE / "_ARCHIVED.json").exists()
    status = json.loads((root / "archive-status.json").read_text(encoding="utf-8"))
    assert status["archive_status"] == "FAILED"
    assert _copies(log) == [
        "nested/data.json",
        "result.txt",
        "archive-manifest.json",
    ]
    assert not (store / REMOTE / "archive-manifest.json").exists()

    monkeypatch.delenv("FAKE_MC_FAIL_ON")
    log.write_text("", encoding="utf-8")
    result = _archive(root)

    assert result["archive_status"] == "VERIFIED"
    assert _copies(log) == ["archive-manifest.json", "_ARCHIVED.json"]
    for name, data in original.items():
        assert (root / name).read_bytes() == data
        assert (store / REMOTE / name).read_bytes() == data


def test_archive_command_runs_end_to_end(tmp_path, object_store):
    import subprocess
    import sys

    store, _ = object_store
    root = tmp_path / "run"
    _evidence(root)
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("SYNTHRAN_ARCHIVE_")
    }
    command = [sys.executable, "-m", "synthran.results.archive_cli", str(root)]
    options = [
        "--alias=slices",
        "--bucket=research-bucket",
        "--prefix=SynthRAN/evidence",
        "--collection-id=platform-ci",
        "--source-revision=deadbeef",
        "--remote-suffix=runs/run-ci",
    ]

    missing = subprocess.run(
        [*command, "--collection-id=platform-ci"],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert missing.returncode == 2
    assert "--alias, --bucket and --prefix are required" in missing.stderr

    completed = subprocess.run(
        [*command, *options],
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result["archive_status"] == "VERIFIED"
    assert result["destination"] == REMOTE
    assert (store / REMOTE / "_ARCHIVED.json").is_file()
