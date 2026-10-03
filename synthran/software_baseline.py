"""Compatibility import path for :mod:`synthran.qualification.baseline`.

Importing this path returns that module object itself.
``python -m synthran.software_baseline`` runs the same entrypoint.
"""

import sys

from synthran.qualification import baseline as _target

if __name__ == "__main__":
    raise SystemExit(_target.main())
else:
    sys.modules[__name__] = _target
