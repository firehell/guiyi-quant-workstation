from datetime import UTC, date, datetime
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from guiyi_quant.newow.product_contracts import ProductFrequency

from app.api.market_newow import workstation_historical_chart, workstation_indicators
from app.api.reference_trading import _run
from app.market_data.newow.workstation_history import selected_close
from app.runtime_bindings import ServiceBindingRootUnavailable

NOW = datetime(2026, 11, 28, 8, tzinfo=UTC)
DAY = date(2026, 11, 27)
CLOSE = datetime(2026, 11, 27, 7, tzinfo=UTC)


@pytest.mark.parametrize("requested", [None, DAY])
def test_selected_close_uses_completed_trading_day(requested):
    reader = Mock()
    reader.historical_snapshot_candidates.return_value = [(DAY, CLOSE)]
    assert selected_close(reader, "rb", ProductFrequency.DAILY, requested, NOW, lambda: False) == (DAY, CLOSE)
    assert reader.historical_snapshot_candidates.call_args.kwargs["limit"] == 1


def test_weekly_request_cannot_substitute_a_different_trading_day():
    reader = Mock()
    reader.weekly_snapshot_candidates.return_value = [(DAY, CLOSE)]
    with pytest.raises(ValueError, match="NEWOW_HISTORICAL_SNAPSHOT_UNAVAILABLE"):
        selected_close(reader, "rb", ProductFrequency.WEEKLY, NOW.date(), NOW, lambda: False)
    reader.historical_snapshot_candidates.assert_not_called()


def test_future_date_precedes_reader_access():
    reader = Mock()
    with pytest.raises(ValueError, match="NEWOW_INVALID_AS_OF"):
        selected_close(reader, "rb", ProductFrequency.DAILY, date(2026, 12, 1), NOW, lambda: False)
    assert not reader.mock_calls


@pytest.mark.parametrize(("query", "code"), [
    ("product=PD&frequency=1d", "PRODUCT_RETIRED"),
    ("product=rb&frequency=1d&product=cu", "NEWOW_INVALID_QUERY"),
    ("product=rb&frequency=1d&receipt=wrong", "NEWOW_INVALID_QUERY"),
    ("product=rb&strategy=trend&frequency=1d", "NEWOW_INVALID_QUERY"),
])
def test_invalid_or_retired_indicator_queries_do_not_compute(query, code):
    app = FastAPI()
    app.add_api_route("/indicators", workstation_indicators)
    app.state.develop_canonical_chart_readonly = True
    response = TestClient(app).get("/indicators?" + query)
    assert response.status_code in (409, 422)
    assert response.json()["detail"]["code"] == code


def test_missing_archive_binding_has_service_status():
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as error:
        _run(Mock(side_effect=ServiceBindingRootUnavailable("SERVICE_BINDING_ROOT_UNAVAILABLE")))
    assert error.value.status_code == 503
    assert error.value.detail == {"code": "SERVICE_BINDING_ROOT_UNAVAILABLE"}


def test_repeated_weekly_endpoint_is_scoped_to_its_formal_receipt(tmp_path):
    from app.market_data.after_market_history import _digest, publish_history
    from app.market_data.newow.market_reference_sections import _load, _path, _SCHEMA

    reference = {"stream_id": "reference-stream:" + "e" * 64, "revision_id": "r1", "seq": 1, "cutoff": CLOSE}
    data = {**reference, "schema": _SCHEMA, "cutoff": CLOSE.isoformat(), "chart": {}, "sections": {}}
    old, new = "a" * 64, "b" * 64
    for key, receipt in ((reference, old), ({**reference, "receipt": new}, new)):
        content = {**data, "receipt": receipt}
        publish_history(_path(tmp_path, key), {**content, "sha256": _digest(content)})
        assert _load(tmp_path, {**reference, "receipt": receipt})["receipt"] == receipt
        if receipt == old:
            assert _load(tmp_path, {**reference, "receipt": new}) is None
    assert _load(tmp_path, {**reference, "receipt": old})["receipt"] == old


def test_isolated_reference_mode_disallows_interactive_recompute(monkeypatch):
    monkeypatch.setenv("GUIYI_NEWOW_REFERENCE_MODE", "market_foundation_isolated")
    app = FastAPI()
    app.add_api_route("/indicators", workstation_indicators)
    response = TestClient(app).get("/indicators?product=rb&frequency=1d")
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "PREVIEW_ROUTE_FORBIDDEN"


def test_workstation_registers_on_demand_indicators_without_background_archive():
    from app.main import app

    paths = set(app.openapi()["paths"])
    assert "/api/v1/market/newow/indicators" in paths
    assert "/api/v1/market/newow/archived-indicators" not in paths
    assert "/api/v1/market/newow/historical-chart" in paths
    assert "/api/v1/market/newow/archived-trade-endpoint" in paths
    assert not any(path.startswith("/api/v1/reference-trading/") for path in paths)
    assert not ({"/api/market/messages", "/api/v1/market/{symbol}/htdy/snapshot",
                 "/api/v1/market/{symbol}/subing/reference",
                 "/api/v1/market/newow/strategy-detail", "/api/v1/market/newow/ai-analysis"} & paths)



def test_archived_trade_route_requires_a_retired_matching_product(monkeypatch):
    from app.api import reference_trading
    from app.main import app
    from app.services import reference_trade_endpoint

    frame = {"bar_end": CLOSE.isoformat(), "trading_day": DAY.isoformat(), "physical_contract": "PR2701",
             "product": "pr", "frequency": "60m", "formula_versions": {"trend": "v1"},
             "calculation_segment_id": "segment", "segment_id": "owner", "source_bar_sha256": "a" * 64,
             "actions": [{"signal_id": "action", "kind": "BUILD", "reference_price": "6000"}]}
    stream = {"product": "pr", "frequency": "60m", "formula_versions": frame["formula_versions"],
              "recording_mode": "historical_replay", "strategy_code": "newow_trend"}
    trade = {"reference_trade_id": "trade", "status": "OPEN", "entry_bar_end": CLOSE.isoformat(),
             "entry_trading_day": DAY.isoformat(), "entry_action_id": "action", "entry_reference_price": "6000",
             "physical_contract": "PR2701", "calculation_segment_id": "segment", "owner_segment_id": "owner"}
    reader = Mock()
    reader.trades.return_value = {"stream": stream, "items": [trade], "revision_id": "revision", "seq": 1}
    archive = Mock(return_value={"frames": [frame]})
    monkeypatch.setattr(reference_trading, "_reader", lambda _: reader)
    monkeypatch.setattr(reference_trade_endpoint, "present_saved_chart", archive)
    client = TestClient(app)
    url = "/api/v1/market/newow/archived-trade-endpoint"
    params = {"stream_id": "stream", "trade_id": "trade", "leg": "entry", "through": DAY.isoformat(),
              "cutoff": CLOSE.isoformat(), "snapshot": "snapshot"}

    assert client.get(url, params={**params, "product": "pp"}).status_code == 404
    reader.trades.assert_not_called()
    assert client.get(url, params={**params, "product": "sn"}).status_code == 409
    archive.assert_not_called()
    response = client.get(url, params={**params, "product": "PR"})
    assert response.status_code == 200
    assert response.json()["action_id"] == "action"
    assert response.json()["source_bar_sha256"] == "a" * 64
    assert response.json()["revision_id"] == "revision"


@pytest.mark.parametrize(("actual_product", "mode"), [("pp", "historical_replay"), ("pr", "forward_observation")])
def test_archived_trade_query_checks_stream_scope_before_snapshot(monkeypatch, actual_product, mode):
    from contextlib import nullcontext
    from types import SimpleNamespace

    from app.reference_trading import query

    reader = query.HistoricalReferenceQuery(lambda: nullcontext(object()))
    monkeypatch.setattr(query, "readonly_transaction", lambda *_args, **_kwargs: nullcontext())
    monkeypatch.setattr(reader, "_resolve", lambda *_: SimpleNamespace(product=actual_product, recording_mode=mode))
    snapshot = Mock(side_effect=AssertionError("wrong-scope stream reached snapshot resolution"))
    monkeypatch.setattr(reader, "_snapshot", snapshot)
    with pytest.raises(query.QueryConflict, match="REFERENCE_TRADE_ENDPOINT_UNAVAILABLE"):
        reader.trades("stream", since=DAY, through=DAY, cutoff=CLOSE, expected_product="pr")
    snapshot.assert_not_called()

@pytest.mark.parametrize(("query", "code"), [
    ("product=PD&strategy=trend&frequency=1d", "PRODUCT_RETIRED"),
    ("product=rb&strategy=trend&frequency=1d&product=cu", "NEWOW_INVALID_QUERY"),
    ("product=rb&strategy=trend&frequency=1d&receipt=wrong", "NEWOW_INVALID_QUERY"),
])
def test_invalid_or_retired_historical_queries_do_not_compute(query, code, monkeypatch):
    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "rqdata_minute")
    app = FastAPI()
    app.add_api_route("/historical-chart", workstation_historical_chart)
    response = TestClient(app).get("/historical-chart?" + query)
    assert response.status_code in (409, 422)
    assert response.json()["detail"]["code"] == code



def test_isolated_mode_disallows_historical_chart(monkeypatch):
    monkeypatch.setenv("GUIYI_NEWOW_REFERENCE_MODE", "market_foundation_isolated")
    app = FastAPI()
    app.add_api_route("/historical-chart", workstation_historical_chart)
    response = TestClient(app).get("/historical-chart?product=rb&strategy=trend&frequency=1d")
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "PREVIEW_ROUTE_FORBIDDEN"


def test_develop_app_binding_allows_validation_without_enabling_formal_mode(monkeypatch):
    monkeypatch.delenv("GUIYI_NEWOW_REFERENCE_MODE", raising=False)
    monkeypatch.delenv("GUIYI_MARKET_SOURCE", raising=False)
    app = FastAPI()
    app.add_api_route("/historical-chart", workstation_historical_chart)
    client = TestClient(app)
    query = "/historical-chart?product=rb&strategy=trend&frequency=1d&receipt=wrong"
    assert client.get(query).json()["detail"]["code"] == "MARKET_REFERENCE_NOT_ENABLED"
    app.state.develop_canonical_chart_readonly = True
    assert client.get(query).json()["detail"]["code"] == "NEWOW_INVALID_QUERY"
