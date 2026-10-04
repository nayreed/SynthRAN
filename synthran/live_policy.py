"""Deprecated import path for :mod:`synthran.qualification.policy.software`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.qualification.policy import software as _target

warnings.warn(
    "synthran.live_policy is deprecated; import synthran.qualification.policy.software",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
