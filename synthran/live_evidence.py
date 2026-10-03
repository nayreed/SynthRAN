"""Compatibility import path for :mod:`synthran.qualification.evidence.software`.

Importing this path returns that module object itself.
"""

import sys

from synthran.qualification.evidence import software as _target

sys.modules[__name__] = _target
