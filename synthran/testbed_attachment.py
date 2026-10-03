"""Compatibility import path for :mod:`synthran.testbed.attachment`.

Importing this path returns that module object itself.
"""

import sys

from synthran.testbed import attachment as _target

sys.modules[__name__] = _target
