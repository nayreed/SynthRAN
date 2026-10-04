"""Deprecated import path for :mod:`synthran.results.archive_cli`.

Importing this path returns that module object itself and warns.
``python -m synthran.archive_cli`` runs the same entrypoint after a notice;
run ``synthran results archive`` instead.
"""

import sys
import warnings

from synthran.results import archive_cli as _target

if __name__ == "__main__":
    print(
        "python -m synthran.archive_cli is deprecated; run synthran results archive",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.archive_cli is deprecated; import synthran.results.archive_cli",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
