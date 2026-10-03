"""Compatibility import path for :mod:`synthran.qualification.campaign.physical`.

Importing this path returns that module object itself.
``python -m synthran.physical_campaign`` runs the same entrypoint.
"""

import sys

from synthran.qualification.campaign import physical as _target

if __name__ == "__main__":
    raise SystemExit(_target.main())
else:
    sys.modules[__name__] = _target
