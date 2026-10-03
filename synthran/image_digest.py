"""Compatibility import path for :mod:`synthran.testbed.support.image_digest`.

Importing this path returns that module object itself.
``python -m synthran.image_digest`` runs the same entrypoint.
"""

import sys

from synthran.testbed.support import image_digest as _target

if __name__ == "__main__":
    _target.main()
else:
    sys.modules[__name__] = _target
