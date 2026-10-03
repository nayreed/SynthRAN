"""Compatibility import path for :mod:`synthran.testbed.inventory`.

Importing this path returns that module object itself.
``python -m synthran.inventory`` runs the same entrypoint.
"""

import sys

from synthran.testbed import inventory as _target

if __name__ == "__main__":
    _target.main()
else:
    sys.modules[__name__] = _target
