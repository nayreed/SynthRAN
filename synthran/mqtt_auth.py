"""Compatibility import path for :mod:`synthran.services.mqtt_auth`.

Importing this path returns that module object itself.
"""

import sys

from synthran.services import mqtt_auth as _target

sys.modules[__name__] = _target
