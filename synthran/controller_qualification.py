"""Compatibility import path for :mod:`synthran.qualification.controller`.

Importing this path returns that module object itself.
``python -m synthran.controller_qualification`` runs the same entrypoint.
"""

import sys

from synthran.qualification import controller as _target

if __name__ == "__main__":
    _target.main()
else:
    sys.modules[__name__] = _target
