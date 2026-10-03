"""Deprecated import path for :mod:`synthran.testbed.reservation.pos`.

Importing this path returns that module object itself and warns.
``python -m synthran.reservation`` runs the same entrypoint after a notice;
run ``synthran testbed reserve`` instead.
"""

import sys
import warnings

from synthran.testbed.reservation import pos as _target

if __name__ == "__main__":
    print(
        "python -m synthran.reservation is deprecated; run synthran testbed reserve",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.reservation is deprecated; import synthran.testbed.reservation.pos",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
