"""Compatibility import path for :mod:`synthran.results.archive_cli`.

Importing this path returns that module object itself.
``python -m synthran.archive_cli`` runs the same entrypoint.
"""

import sys

from synthran.results import archive_cli as _target

if __name__ == "__main__":
    _target.main()
else:
    sys.modules[__name__] = _target
