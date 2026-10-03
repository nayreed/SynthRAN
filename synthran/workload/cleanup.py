"""Compatibility import path for :mod:`synthran.agents.publisher_cleanup`.

Importing this path returns that module object itself.
``python -m synthran.workload.cleanup`` runs the same entrypoint.
"""

import sys

from synthran.agents import publisher_cleanup as _target

if __name__ == "__main__":
    _target.main()
else:
    sys.modules[__name__] = _target
