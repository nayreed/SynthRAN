"""Deprecated import path for :mod:`synthran.testbed.support.image_digest`.

Importing this path returns that module object itself and warns.
``python -m synthran.image_digest`` runs the same entrypoint after a notice;
run ``synthran testbed image-digest`` instead.
"""

import sys
import warnings

from synthran.testbed.support import image_digest as _target

if __name__ == "__main__":
    print(
        "python -m synthran.image_digest is deprecated; run synthran testbed image-digest",
        file=sys.stderr,
    )
    _target.main()
else:
    warnings.warn(
        "synthran.image_digest is deprecated; import synthran.testbed.support.image_digest",
        DeprecationWarning,
        stacklevel=2,
    )
    sys.modules[__name__] = _target
