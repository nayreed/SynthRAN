"""Deprecated import path for :mod:`synthran.testbed.reservation.release`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.testbed.reservation import release as _target

warnings.warn(
    "synthran.reservation_release is deprecated; import synthran.testbed.reservation.release",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
