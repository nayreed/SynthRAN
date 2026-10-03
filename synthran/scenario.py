"""Compatibility import path for :mod:`synthran.testbed.scenario`.

Importing this path returns that module object itself.
"""

import sys

from synthran.testbed import scenario as _target

sys.modules[__name__] = _target
