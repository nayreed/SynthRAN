"""Record sanitized local runtime provenance for a SynthRAN run."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
from pathlib import Path
import re
import sys

from synthran.core.hashing import file_sha256
from synthran.core.paths import SOURCE_ROOT
from synthran.core.process import run_text
from synthran.core.errors import run_command

ROOT = SOURCE_ROOT
HOME = Path.home()


def _sanitize_text(value: str) -> str:
    text = value.replace(str(ROOT), "<synthran-root>")
    text = text.replace(str(HOME), "~")
    text = re.sub(r"(https?://)[^/@\s:]+:[^/@\s]+@", r"\1<redacted>@", text)
    return text


def _sanitize(value):
    if isinstance(value, dict):
        return {
            _sanitize_text(str(key)): _sanitize(item) for key, item in value.items()
        }
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    if isinstance(value, str):
        return _sanitize_text(value)
    return value


def _command(argv: list[str]) -> dict:
    result = run_text(argv, cwd=ROOT)
    return {
        "returncode": result.returncode,
        "stdout": _sanitize_text(result.stdout.strip()),
        "stderr": _sanitize_text(result.stderr.strip()),
    }


def _sha256(path: Path) -> str | None:
    if not path.is_file():
        return None
    return file_sha256(path)


def collect(run_dir: Path) -> Path:
    git_head = _command(["git", "rev-parse", "HEAD"])
    git_status = _command(["git", "status", "--porcelain=v1", "--untracked-files=no"])
    pip_freeze = _command([sys.executable, "-m", "pip", "freeze", "--all"])
    ansible = _command([str(Path(sys.executable).with_name("ansible")), "--version"])
    galaxy = _command(
        [
            str(Path(sys.executable).with_name("ansible-galaxy")),
            "collection",
            "list",
            "--format",
            "json",
        ]
    )
    try:
        collections = (
            _sanitize(json.loads(galaxy["stdout"]))
            if galaxy["returncode"] == 0
            else None
        )
    except json.JSONDecodeError:
        collections = None

    status_bytes = git_status["stdout"].encode()
    value = {
        "schema_version": 1,
        "source": {
            "revision": git_head["stdout"]
            if git_head["returncode"] == 0
            else "unknown",
            "dirty_worktree": bool(git_status["stdout"]),
            "worktree_status_sha256": hashlib.sha256(status_bytes).hexdigest(),
        },
        "controller": {
            "python": _sanitize_text(sys.version),
            "executable": Path(sys.executable).name,
            "platform": _sanitize_text(platform.platform()),
            "machine": platform.machine(),
            "pip_freeze": sorted(
                _sanitize_text(line)
                for line in pip_freeze["stdout"].splitlines()
                if line
            ),
            "ansible_version": ansible["stdout"],
            "galaxy_collections": collections,
        },
        "declarations": {
            str(path.relative_to(ROOT)): _sha256(path)
            for path in (
                ROOT / "pyproject.toml",
                ROOT / "deployment/collections/requirements.yml",
                ROOT / "deployment/group_vars/all/all.yml",
            )
        },
    }
    output = run_dir / "provenance" / "controller.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return output


def _main(argv=None) -> None:
    parser = argparse.ArgumentParser(
        prog="synthran testbed provenance", description=__doc__
    )
    parser.add_argument("--run-dir", type=Path, required=True)
    args = parser.parse_args(argv)
    print(collect(args.run_dir.resolve()))


def main(argv=None) -> None:
    """Run the command; an expected failure is reported in one line."""
    return run_command(lambda: _main(argv), program="synthran testbed provenance")


if __name__ == "__main__":
    main()
