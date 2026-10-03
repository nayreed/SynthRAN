"""Compatibility import path for :mod:`synthran.agents.wrong_route`.

Importing this path returns that module object itself.
``python -m synthran.execution.wrong_route`` runs the same entrypoint.
"""

import sys

from synthran.agents import wrong_route as _target

if __name__ == "__main__":
    _target.main()
else:
    sys.modules[__name__] = _target
