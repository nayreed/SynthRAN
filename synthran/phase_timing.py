"""Compatibility import path for :mod:`synthran.testbed.support.phase_timing`.

Importing this path returns that module object itself.
``python -m synthran.phase_timing`` runs the same entrypoint.
"""

import sys

from synthran.testbed.support import phase_timing as _target

if __name__ == "__main__":
    _target.main()
else:
    sys.modules[__name__] = _target
