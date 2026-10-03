"""Compatibility import path for :mod:`synthran.qualification.policy.software`.

Importing this path returns that module object itself.
"""

import sys

from synthran.qualification.policy import software as _target

sys.modules[__name__] = _target
