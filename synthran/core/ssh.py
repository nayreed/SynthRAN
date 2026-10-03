"""OpenSSH option profiles for the hosts SynthRAN reaches.

Each profile reproduces one established policy exactly. They differ on
purpose: the R2Lab Faraday gateway ignores the controller's ~/.ssh/config,
while SOP node probes and the Ansible connection arguments inherit it.
"""

from __future__ import annotations

from pathlib import Path
import shlex

FARADAY_HOST = "faraday.inria.fr"


def _options(*settings: str) -> list[str]:
    options: list[str] = []
    for setting in settings:
        options += ["-o", setting]
    return options


def gateway_options(
    host: str,
    known_hosts: str | Path,
    identity_file: str = "",
    *,
    connect_timeout: int = 15,
) -> list[str]:
    """Non-interactive options for an R2Lab gateway.

    Only Faraday is isolated from the controller's SSH configuration with
    ``-F /dev/null``.
    """

    options = ["-F", "/dev/null"] if host == FARADAY_HOST else []
    options += _options(
        f"UserKnownHostsFile={known_hosts}",
        "StrictHostKeyChecking=accept-new",
        "BatchMode=yes",
        f"ConnectTimeout={connect_timeout}",
    )
    if identity_file:
        options += ["-i", identity_file, *_options("IdentitiesOnly=yes")]
    return options


def node_probe_options(*, connect_timeout: int = 5) -> list[str]:
    """Options for a reachability probe of a SOP node as root."""

    return _options(
        "BatchMode=yes",
        f"ConnectTimeout={connect_timeout}",
        "StrictHostKeyChecking=accept-new",
    )


def ansible_common_args(known_hosts: Path, extra: str = "") -> str:
    """``ansible_ssh_common_args`` pinning the run's known-hosts file."""

    rendered = shlex.join(
        _options(
            f"UserKnownHostsFile={known_hosts}",
            "StrictHostKeyChecking=accept-new",
        )
    )
    return rendered + (f" {extra.strip()}" if extra.strip() else "")
