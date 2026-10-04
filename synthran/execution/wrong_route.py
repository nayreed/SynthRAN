"""Deprecated import path for :mod:`synthran.agents.wrong_route`.

Importing this path returns that module object itself and warns.
``python -m synthran.execution.wrong_route`` runs the same entrypoint after a notice;
run ``python -m synthran.agents.wrong_route`` instead.
"""

import sys
import warnings

from synthran.agents import wrong_route as _target

if __name__ == "__main__":
    print(
        "python -m synthran.execution.wrong_route is deprecated; run python -m synthran.agents.wrong_route",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.execution.wrong_route is deprecated; import synthran.agents.wrong_route",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
