"""Deprecated import path for :mod:`synthran.testbed.reservation.host_preparation`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.testbed.reservation import host_preparation as _target

warnings.warn(
    "synthran.host_preparation is deprecated; import synthran.testbed.reservation.host_preparation",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
