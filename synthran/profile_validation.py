"""Deprecated import path for :mod:`synthran.testbed.profile_validation`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.testbed import profile_validation as _target

warnings.warn(
    "synthran.profile_validation is deprecated; import synthran.testbed.profile_validation",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
