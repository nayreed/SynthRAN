"""Compatibility import path for :mod:`synthran.testbed.identity`.

Importing this path returns that module object itself.
"""

import sys

from synthran.testbed import identity as _target

sys.modules[__name__] = _target
