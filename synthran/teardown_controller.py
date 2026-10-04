"""Deprecated import path for :mod:`synthran.testbed.teardown.controller`.

Importing this path returns that module object itself and warns.
``python -m synthran.teardown_controller`` runs the same entrypoint after a notice;
run ``synthran testbed teardown`` instead.
"""

import sys
import warnings

from synthran.testbed.teardown import controller as _target

if __name__ == "__main__":
    print(
        "python -m synthran.teardown_controller is deprecated; run synthran testbed teardown",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.teardown_controller is deprecated; import synthran.testbed.teardown.controller",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
