"""Deprecated import path for :mod:`synthran.services.mqtt_auth`.

Importing this path returns that module object itself and warns.
"""

import sys
import warnings

from synthran.services import mqtt_auth as _target

warnings.warn(
    "synthran.mqtt_auth is deprecated; import synthran.services.mqtt_auth",
    DeprecationWarning,
    stacklevel=2,
)
sys.modules[__name__] = _target
