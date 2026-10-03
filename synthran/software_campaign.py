"""Compatibility import path for :mod:`synthran.qualification.campaign.software`.

Importing this path returns that module object itself.
``python -m synthran.software_campaign`` runs the same entrypoint.
"""

import sys

from synthran.qualification.campaign import software as _target

if __name__ == "__main__":
    raise SystemExit(_target.main())
else:
    sys.modules[__name__] = _target
