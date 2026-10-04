"""Deprecated import path for :mod:`synthran.testbed.support.provenance`.

Importing this path returns that module object itself and warns.
``python -m synthran.provenance`` runs the same entrypoint after a notice;
run ``synthran testbed provenance`` instead.
"""

import sys
import warnings

from synthran.testbed.support import provenance as _target

if __name__ == "__main__":
    print(
        "python -m synthran.provenance is deprecated; run synthran testbed provenance",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.provenance is deprecated; import synthran.testbed.support.provenance",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
