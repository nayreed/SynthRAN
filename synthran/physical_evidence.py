"""Compatibility import path for :mod:`synthran.qualification.evidence.physical`.

Importing this path returns that module object itself.
"""

import sys

from synthran.qualification.evidence import physical as _target

sys.modules[__name__] = _target
