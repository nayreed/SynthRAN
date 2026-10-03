"""Deprecated import path for :mod:`synthran.testbed.support.phase_timing`.

Importing this path returns that module object itself and warns.
``python -m synthran.phase_timing`` runs the same entrypoint after a notice;
run ``synthran testbed timing`` instead.
"""

import sys
import warnings

from synthran.testbed.support import phase_timing as _target

if __name__ == "__main__":
    print(
        "python -m synthran.phase_timing is deprecated; run synthran testbed timing",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.phase_timing is deprecated; import synthran.testbed.support.phase_timing",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
