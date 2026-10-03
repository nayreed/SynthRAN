"""Compatibility import path for :mod:`synthran.testbed.profile_validation`.

Importing this path returns that module object itself.
"""

import sys

from synthran.testbed import profile_validation as _target

sys.modules[__name__] = _target
