"""Deprecated import path for :mod:`synthran.agents.publisher_cleanup`.

Importing this path returns that module object itself and warns.
``python -m synthran.workload.cleanup`` runs the same entrypoint after a notice;
run ``python -m synthran.agents.publisher_cleanup`` instead.
"""

import sys
import warnings

from synthran.agents import publisher_cleanup as _target

if __name__ == "__main__":
    print(
        "python -m synthran.workload.cleanup is deprecated; run python -m synthran.agents.publisher_cleanup",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.workload.cleanup is deprecated; import synthran.agents.publisher_cleanup",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
