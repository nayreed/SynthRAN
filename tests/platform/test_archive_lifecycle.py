"""Archive lifecycle contracts formerly embedded in workflow orchestration."""

from __future__ import annotations

import json

import pytest

from synthran import archive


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
