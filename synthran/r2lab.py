"""Compatibility import path for :mod:`synthran.testbed.reservation.r2lab`.

Importing this path returns that module object itself.
"""

import sys

from synthran.testbed.reservation import r2lab as _target

sys.modules[__name__] = _target
