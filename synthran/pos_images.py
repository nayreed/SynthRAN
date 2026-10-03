"""Compatibility import path for :mod:`synthran.testbed.reservation.images`.

Importing this path returns that module object itself.
"""

import sys

from synthran.testbed.reservation import images as _target

sys.modules[__name__] = _target
