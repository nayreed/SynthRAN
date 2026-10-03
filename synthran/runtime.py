"""Deprecated import path for :mod:`synthran.testbed.support.runtime`.

Importing this path returns that module object itself and warns.
``python -m synthran.runtime`` runs the same entrypoint after a notice;
run ``synthran testbed runtime`` instead.
"""

import sys
import warnings

from synthran.testbed.support import runtime as _target

if __name__ == "__main__":
    print(
        "python -m synthran.runtime is deprecated; run synthran testbed runtime",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.runtime is deprecated; import synthran.testbed.support.runtime",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
