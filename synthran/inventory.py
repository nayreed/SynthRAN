"""Deprecated import path for :mod:`synthran.testbed.inventory`.

Importing this path returns that module object itself and warns.
``python -m synthran.inventory`` runs the same entrypoint after a notice;
run ``synthran testbed inventory`` instead.
"""

import sys
import warnings

from synthran.testbed import inventory as _target

if __name__ == "__main__":
    print(
        "python -m synthran.inventory is deprecated; run synthran testbed inventory",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.inventory is deprecated; import synthran.testbed.inventory",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
