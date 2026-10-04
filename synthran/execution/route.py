"""Deprecated import path for :mod:`synthran.agents.route`.

Importing this path returns that module object itself and warns.
``python -m synthran.execution.route`` runs the same entrypoint after a notice;
run ``python -m synthran.agents.route`` instead.
"""

import sys
import warnings

from synthran.agents import route as _target

if __name__ == "__main__":
    print(
        "python -m synthran.execution.route is deprecated; run python -m synthran.agents.route",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.execution.route is deprecated; import synthran.agents.route",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
