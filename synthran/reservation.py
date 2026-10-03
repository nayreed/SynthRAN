"""Compatibility import path for :mod:`synthran.testbed.reservation.pos`.

Importing this path returns that module object itself.
``python -m synthran.reservation`` runs the same entrypoint.
"""

import sys

from synthran.testbed.reservation import pos as _target

if __name__ == "__main__":
    raise SystemExit(_target.main())
else:
    sys.modules[__name__] = _target
