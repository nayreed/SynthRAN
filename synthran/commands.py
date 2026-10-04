"""The ``main`` of each command ``synthran`` delegates to another module.

They run on the controller; the staged reader runtime never imports this
module. Each owner is imported only when its command runs.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any


def owner_main(owner: str) -> Callable[..., Any]:
    """The ``main(argv)`` of ``owner``, a module named in ``synthran.cli.DELEGATED``."""
    if owner == "synthran.execution.path":
        from synthran.execution.path import main
    elif owner == "synthran.qualification.baseline":
        from synthran.qualification.baseline import main
    elif owner == "synthran.qualification.campaign.physical":
        from synthran.qualification.campaign.physical import main
    elif owner == "synthran.qualification.campaign.software":
        from synthran.qualification.campaign.software import main
    elif owner == "synthran.qualification.controller":
        from synthran.qualification.controller import main
    elif owner == "synthran.qualification.matrix":
        from synthran.qualification.matrix import main
    elif owner == "synthran.results.archive_cli":
        from synthran.results.archive_cli import main
    elif owner == "synthran.testbed.acceptance":
        from synthran.testbed.acceptance import main
    elif owner == "synthran.testbed.inventory":
        from synthran.testbed.inventory import main
    elif owner == "synthran.testbed.reservation.pos":
        from synthran.testbed.reservation.pos import main
    elif owner == "synthran.testbed.state":
        from synthran.testbed.state import main
    elif owner == "synthran.testbed.support.image_digest":
        from synthran.testbed.support.image_digest import main
    elif owner == "synthran.testbed.support.phase_timing":
        from synthran.testbed.support.phase_timing import main
    elif owner == "synthran.testbed.support.provenance":
        from synthran.testbed.support.provenance import main
    elif owner == "synthran.testbed.support.reference_checkout":
        from synthran.testbed.support.reference_checkout import main
    elif owner == "synthran.testbed.support.result_safety":
        from synthran.testbed.support.result_safety import main
    elif owner == "synthran.testbed.support.runtime":
        from synthran.testbed.support.runtime import main
    elif owner == "synthran.testbed.support.stages":
        from synthran.testbed.support.stages import main
    elif owner == "synthran.testbed.teardown.controller":
        from synthran.testbed.teardown.controller import main
    else:
        raise ValueError(f"no synthran command is owned by {owner}")
    return main
