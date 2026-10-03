"""Compatibility import path for :mod:`synthran.results.archive`.

Importing this path returns that module object itself.
"""

import sys

from synthran.results import archive as _target

sys.modules[__name__] = _target
