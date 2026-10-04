"""Deprecated import path for :mod:`synthran.testbed.attachment`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.testbed import attachment as _target

warnings.warn(
    "synthran.testbed_attachment is deprecated; import synthran.testbed.attachment",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
