"""Deprecated import path for :mod:`synthran.testbed.support.reference_checkout`.

Importing this path returns that module object itself and warns.
``python -m synthran.reference_checkout`` runs the same entrypoint after a notice;
run ``synthran testbed reference`` instead.
"""

import sys
import warnings

from synthran.testbed.support import reference_checkout as _target

if __name__ == "__main__":
    print(
        "python -m synthran.reference_checkout is deprecated; run synthran testbed reference",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.reference_checkout is deprecated; import synthran.testbed.support.reference_checkout",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
