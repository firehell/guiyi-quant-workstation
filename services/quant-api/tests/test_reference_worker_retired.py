"""The removed service has neither a launch identity nor an API dependency."""
from pathlib import Path

import pytest

from app.runtime_bindings import CONTRACTS, RuntimeBindingError, ServiceBinding
from app.runtime_contracts import SERVICES
from app.runtime_deployment import observation_progress
from app.runtime_handover import HandoverError, read_service_state


def test_no_worker_can_be_bound_or_open_a_control_file(tmp_path):
    assert "reference-worker" not in SERVICES
    with pytest.raises(RuntimeBindingError):
        ServiceBinding("reference-worker", str(tmp_path), "v2.0.104", "a" * 40, 180, True,
                       {key: "b" * 64 for key in CONTRACTS})
    with pytest.raises(HandoverError, match="RUNTIME_CONTROL_INVALID"):
        read_service_state("reference-worker", runtime_dir=tmp_path)
    assert observation_progress("reference-worker") == {}
    assert not list(tmp_path.iterdir())


def test_only_on_demand_indicator_routes_remain():
    from app.api import market_newow
    routes = {r.path for router in (market_newow.router, getattr(market_newow, "indicator_router", market_newow.router))
              for r in router.routes}
    prefix = "/api/v1/market/newow/"
    assert prefix + "archived-indicators" not in routes
    assert {prefix + "historical-chart", prefix + "indicators"} <= routes
    app = Path(market_newow.__file__).resolve().parents[1]
    assert not (app / "reference_trading/worker_entry.py").exists()
    assert not (app / "market_data/newow/indicator_archive.py").exists()
