"""Compatibility import path for :mod:`synthran.testbed.teardown.controller`.

Importing this path returns that module object itself.
``python -m synthran.teardown_controller`` runs the same entrypoint.
"""

import sys

from synthran.testbed.teardown import controller as _target

if __name__ == "__main__":
    raise SystemExit(_target.main())
else:
    sys.modules[__name__] = _target
