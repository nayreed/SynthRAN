"""Deprecated import path for :mod:`synthran.testbed.identity`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.testbed import identity as _target

warnings.warn(
    "synthran.deployment_identity is deprecated; import synthran.testbed.identity",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
