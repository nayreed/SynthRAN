"""Deprecated import path for :mod:`synthran.testbed.cluster_identity`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.testbed import cluster_identity as _target

warnings.warn(
    "synthran.cluster_identity is deprecated; import synthran.testbed.cluster_identity",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
