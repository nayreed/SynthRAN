"""Deprecated import path for :mod:`synthran.results.archive`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.results import archive as _target

warnings.warn(
    "synthran.archive is deprecated; import synthran.results.archive",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
