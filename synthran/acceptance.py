"""Deprecated import path for :mod:`synthran.testbed.acceptance`.

Importing this path returns that module object itself and warns.
``python -m synthran.acceptance`` runs the same entrypoint after a notice;
run ``synthran testbed acceptance`` instead.
"""

import sys
import warnings

from synthran.testbed import acceptance as _target

if __name__ == "__main__":
    print(
        "python -m synthran.acceptance is deprecated; run synthran testbed acceptance",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.acceptance is deprecated; import synthran.testbed.acceptance",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
