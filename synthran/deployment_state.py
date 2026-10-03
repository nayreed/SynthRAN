"""Deprecated import path for :mod:`synthran.testbed.state`.

Importing this path returns that module object itself and warns.
``python -m synthran.deployment_state`` runs the same entrypoint after a notice;
run ``synthran testbed state`` instead.
"""

import sys
import warnings

from synthran.testbed import state as _target

if __name__ == "__main__":
    print(
        "python -m synthran.deployment_state is deprecated; run synthran testbed state",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.deployment_state is deprecated; import synthran.testbed.state",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
