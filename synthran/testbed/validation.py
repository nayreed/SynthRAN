"""Read-only validation of retained deployment evidence.

Consumers outside the testbed lifecycle, such as results reconciliation, read
deployment evidence through these functions. None of them reserves, deploys,
writes or otherwise changes testbed state.
"""

from synthran.testbed.acceptance import validate_live_evidence as validate_live_evidence
from synthran.testbed.identity import (
    validate_current_cluster_runtime as validate_current_cluster_runtime,
)
from synthran.testbed.state import (
    bindings_match_deployment as bindings_match_deployment,
)
