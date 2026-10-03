"""Compatibility import path for :mod:`synthran.testbed.state`.

Importing this path returns that module object itself.
``python -m synthran.deployment_state`` runs the same entrypoint.
"""

import sys

from synthran.testbed import state as _target

if __name__ == "__main__":
    _target.main()
else:
    sys.modules[__name__] = _target
