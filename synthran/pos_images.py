"""Deprecated import path for :mod:`synthran.testbed.reservation.images`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.testbed.reservation import images as _target

warnings.warn(
    "synthran.pos_images is deprecated; import synthran.testbed.reservation.images",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
