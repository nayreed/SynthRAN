"""The testbed scenario module under the path frozen Ambient-IoT code imports.

``synthran.ambient_iot.scenario`` is byte-frozen (see
``docs/architecture/frozen-snapshot.json``) and imports ``synthran.scenario``;
importing this path returns :mod:`synthran.testbed.scenario` itself.
"""

import sys

from synthran.testbed import scenario as _target

sys.modules[__name__] = _target
