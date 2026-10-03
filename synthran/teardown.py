"""Deprecated import path for :mod:`synthran.testbed.teardown.state`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.testbed.teardown import state as _target

warnings.warn(
    "synthran.teardown is deprecated; import synthran.testbed.teardown.state",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
