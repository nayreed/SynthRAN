"""Deprecated import path for :mod:`synthran.qualification.policy.physical`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.qualification.policy import physical as _target

warnings.warn(
    "synthran.physical_policy is deprecated; import synthran.qualification.policy.physical",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
