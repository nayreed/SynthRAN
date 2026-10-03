"""Compatibility import path for :mod:`synthran.testbed.support.provenance`.

Importing this path returns that module object itself.
``python -m synthran.provenance`` runs the same entrypoint.
"""

import sys

from synthran.testbed.support import provenance as _target

if __name__ == "__main__":
    _target.main()
else:
    sys.modules[__name__] = _target
