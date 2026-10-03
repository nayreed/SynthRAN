"""Compatibility import path for :mod:`synthran.testbed.support.reference_checkout`.

Importing this path returns that module object itself.
``python -m synthran.reference_checkout`` runs the same entrypoint.
"""

import sys

from synthran.testbed.support import reference_checkout as _target

if __name__ == "__main__":
    _target.main()
else:
    sys.modules[__name__] = _target
