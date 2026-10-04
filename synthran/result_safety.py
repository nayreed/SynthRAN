"""Deprecated import path for :mod:`synthran.testbed.support.result_safety`.

Importing this path returns that module object itself and warns.
``python -m synthran.result_safety`` runs the same entrypoint after a notice;
run ``synthran testbed result-safety`` instead.
"""

import sys
import warnings

from synthran.testbed.support import result_safety as _target

if __name__ == "__main__":
    print(
        "python -m synthran.result_safety is deprecated; run synthran testbed result-safety",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.result_safety is deprecated; import synthran.testbed.support.result_safety",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
