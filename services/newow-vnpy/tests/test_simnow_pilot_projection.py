from datetime import UTC, datetime, timedelta

import pytest

from app.simulation_center.readback import ReadbackError
from simnow_pilot_projection import pending_samples


def test_pending_projection_preserves_existing_exact_native_snapshot():
    first = datetime(2026, 12, 8, 13, tzinfo=UTC)
    second = first + timedelta(seconds=3)
    samples = [(first, {"generation": 1}), (second, {"generation": 2})]
    assert pending_samples(
        {"observed_at": first, "facts": {"generation": 1}}, samples
    ) == [{"generation": 2}]
    assert (
        pending_samples({"observed_at": second, "facts": {"generation": 2}}, samples)
        == []
    )
    with pytest.raises(ReadbackError, match="SIMNOW_PROJECTION_DESTINATION_DIVERGED"):
        pending_samples({"observed_at": first, "facts": {"generation": 3}}, samples)
    with pytest.raises(ReadbackError, match="SIMNOW_PROJECTION_DESTINATION_DIVERGED"):
        pending_samples(
            {"observed_at": second + timedelta(seconds=1), "facts": {}}, samples
        )
