"""Compatibility import path for :mod:`synthran.testbed.reservation.host_preparation`.

Importing this path returns that module object itself.
"""

import sys

from synthran.testbed.reservation import host_preparation as _target

sys.modules[__name__] = _target
