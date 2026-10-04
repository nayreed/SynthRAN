"""Deprecated import path for :mod:`synthran.testbed.reservation.r2lab`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.testbed.reservation import r2lab as _target

warnings.warn(
    "synthran.r2lab is deprecated; import synthran.testbed.reservation.r2lab",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
