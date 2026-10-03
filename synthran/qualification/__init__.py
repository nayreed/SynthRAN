"""Canonical deployment candidates and honest qualification claims.

The package keeps the names of the former ``synthran.qualification`` module:
the candidate-matrix contract owned by ``synthran.testbed.candidates`` and the
GitHub Actions matrix command of ``synthran.qualification.matrix``.
``python -m synthran.qualification`` runs that command.
"""

from synthran.qualification.matrix import (
    github_matrix as github_matrix,
    main as main,
)
from synthran.testbed.candidates import (
    CONFIGS as CONFIGS,
    LEVELS as LEVELS,
    deployment_row as deployment_row,
    deployment_row_by_id as deployment_row_by_id,
    load_matrix as load_matrix,
    require_candidate as require_candidate,
    validate_matrix as validate_matrix,
)
