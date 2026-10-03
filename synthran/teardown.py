"""Compatibility import path for :mod:`synthran.testbed.teardown.state`.

Importing this path returns that module object itself.
"""

import sys

from synthran.testbed.teardown import state as _target

sys.modules[__name__] = _target
