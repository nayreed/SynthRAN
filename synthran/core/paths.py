"""Locations of the installed package and its source checkout.

Package resources (configs, data, Ansible roles shipped in the wheel) resolve
against ``PACKAGE_ROOT``. Deployment assets, third-party pins and the local
``.synthran`` state belong to a source checkout and resolve against
``SOURCE_ROOT``; operations that need them can call ``require_checkout``.
Scenario-relative inputs and caller-provided outputs are resolved by their
owners, never against either root.
"""

from __future__ import annotations

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PACKAGE_ROOT.parent


def require_checkout(*relative: str, purpose: str, root: Path = SOURCE_ROOT) -> Path:
    """Return ``root`` if it holds every checkout path an operation needs.

    Raises ``FileNotFoundError`` naming the operation and the first missing
    path, for example when the package runs from an installed wheel.
    """

    for name in relative:
        path = root / name
        if not path.exists():
            raise FileNotFoundError(
                f"{purpose} requires a SynthRAN source checkout; missing {path}"
            )
    return root
