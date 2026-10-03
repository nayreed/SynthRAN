"""Compatibility import path for :mod:`synthran.testbed.support.result_safety`.

Importing this path returns that module object itself.
``python -m synthran.result_safety`` runs the same entrypoint.
"""

import sys

from synthran.testbed.support import result_safety as _target

if __name__ == "__main__":
    _target.main()
else:
    sys.modules[__name__] = _target
