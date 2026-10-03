"""Deprecated import path for :mod:`synthran.qualification.evidence.software`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.qualification.evidence import software as _target

warnings.warn(
    "synthran.live_evidence is deprecated; import synthran.qualification.evidence.software",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
