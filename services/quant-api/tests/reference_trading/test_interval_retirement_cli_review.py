"""A lost maintenance lease must stop the operation."""
from types import SimpleNamespace

import pytest

from app.market_data.catalog import _PostgresMaintenanceLease


def test_lease_loss_never_reacquires_lock():
    queries = []
    def other_backend_has_lock(query, params):
        queries.append(str(query))
        return False

    connection = SimpleNamespace(closed=False, invalidated=False, scalar=other_backend_has_lock)
    lease = _PostgresMaintenanceLease(connection, close_on_release=False)
    with pytest.raises(RuntimeError, match="MAINTENANCE_LEASE_LOST"):
        lease.assert_held()
    assert len(queries) == 1 and "pid=pg_backend_pid()" in queries[0]
    assert "pg_try_advisory_lock" not in queries[0]
    connection.invalidated = True
    with pytest.raises(RuntimeError, match="MAINTENANCE_LEASE_LOST"):
        lease.assert_held()
    assert len(queries) == 1
