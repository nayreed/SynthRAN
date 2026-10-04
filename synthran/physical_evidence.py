"""Deprecated import path for :mod:`synthran.qualification.evidence.physical`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.qualification.evidence import physical as _target

warnings.warn(
    "synthran.physical_evidence is deprecated; import synthran.qualification.evidence.physical",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
