"""Locations of the installed package and its source checkout.

Package resources (configs, data, Ansible roles shipped in the wheel) resolve
against ``PACKAGE_ROOT``. Deployment assets, third-party pins and the local
``.synthran`` state belong to a source checkout and resolve against
``SOURCE_ROOT``; operations that need them call ``checkout_root`` or
``require_checkout`` when they run, never at import. Scenario-relative inputs
and caller-provided outputs are resolved by their owners, never against
either root, and no production code changes the working directory.
"""

from __future__ import annotations

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parents[1]
SOURCE_ROOT = PACKAGE_ROOT.parent

# Present in every source checkout and absent from an installed distribution.
CHECKOUT_MARKER = "deployment/ansible.cfg"


def checkout_root(purpose: str) -> Path:
    """The source checkout whose deployment assets and local state ``purpose`` uses.

    The checkout the package runs from comes first. A package installed
    outside a checkout uses the working directory when that is a checkout,
    as the deployment scripts do. Otherwise ``FileNotFoundError`` names the
    operation. Nothing is resolved until an operation needs the checkout.
    """

    for root in (SOURCE_ROOT, Path.cwd()):
        if (root / CHECKOUT_MARKER).is_file():
            return root
    raise FileNotFoundError(
        f"{purpose} requires a SynthRAN source checkout; {CHECKOUT_MARKER} is "
        f"missing from {SOURCE_ROOT} and from the working directory"
    )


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
