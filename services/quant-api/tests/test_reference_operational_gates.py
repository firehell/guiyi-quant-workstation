"""The old receiver can no longer take part in a live handover."""

import pytest

from app.runtime_deployment import DeploymentError, _ready_path, execute_handover


@pytest.mark.parametrize("name", ["reference-worker", "reference-worker-candidate", "unknown"])
def test_retired_handover_rejected_before_preparation(name):
    with pytest.raises(DeploymentError, match="CANDIDATE_IDENTITY_INVALID"):
        _ready_path(name, "a" * 32)
    with pytest.raises(DeploymentError, match="CANDIDATE_IDENTITY_INVALID"):
        execute_handover(name, None, None, backend=object(), commit_binding=lambda: pytest.fail("unexpected CAS"))
