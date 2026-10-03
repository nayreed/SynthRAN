"""Compatibility import path for :mod:`synthran.testbed.reservation.release`.

Importing this path returns that module object itself.
"""

import sys

from synthran.testbed.reservation import release as _target

sys.modules[__name__] = _target
