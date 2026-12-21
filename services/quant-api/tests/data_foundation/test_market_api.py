from __future__ import annotations

from datetime import UTC, date, datetime
from decimal import Decimal
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.main import app
from app.market_data.domain import (
    CanonicalBar,
    MarketSeriesPageResult,
    ResolvedContractSegment,
    SeriesKind,
)
from app.market_data.market_data_service import MarketDataError


class FakeService:
    def query_page(self, request):
        bar = CanonicalBar(
            datetime(2025, 1, 2, 7, tzinfo=UTC),
            date(2025, 1, 2),
            Decimal("100"),
            Decimal("101"),
            Decimal("99"),
            Decimal("100"),
            Decimal("10"),
            Decimal("1000"),
            Decimal("20"),
        )
        return MarketSeriesPageResult(
            request_identity={
                "series_kind": request.series_kind.value,
                "symbol": request.symbol,
                "contract": request.contract,
                "frequency": request.frequency.value,
                "before": request.before.isoformat() if request.before else None,
                "limit": request.limit,
            },
            bars=(bar,),
            canonical_coverage=(bar.bar_end, bar.bar_end),
            has_more_before=True,
            next_before=bar.bar_end,
            resolved_contract_segments=(
                ResolvedContractSegment("JM2509", date(2025, 1, 2), date(2025, 1, 2)),
            ),
        )


def test_market_bars_page_has_cursor_contract_and_default_limit(monkeypatch) -> None:
    fake = FakeService()
    monkeypatch.setattr("app.api.market.build_market_data_service", lambda _session: fake)

    response = TestClient(app).get(
        "/api/v1/market/bars/page",
        params={
            "series_kind": "actual_dominant",
            "symbol": "jm",
            "frequency": "1d",
            "before": "2025-01-03T00:00:00Z",
        },
    )

    assert response.status_code == 200
    payload = response.json()
    assert set(payload) == {
        "request",
        "bars",
        "canonical_coverage",
        "page",
        "resolved_contract_segments",
    }
    assert payload["request"]["limit"] == 1200
    assert payload["request"]["before"] == "2025-01-03T00:00:00+00:00"
    assert payload["page"] == {
        "has_more_before": True,
        "next_before": "2025-01-02T07:00:00Z",
    }


def test_market_bars_page_validates_contract_and_limit(monkeypatch) -> None:
    monkeypatch.setattr("app.api.market.build_market_data_service", lambda _session: FakeService())
    client = TestClient(app)
    base = {"symbol": "jm", "frequency": "1d"}

    missing_contract = client.get(
        "/api/v1/market/bars/page",
        params={**base, "series_kind": "contract"},
    )
    invalid_limit = client.get(
        "/api/v1/market/bars/page",
        params={**base, "series_kind": "continuous", "limit": 2001},
    )

    assert missing_contract.status_code == 422
    assert invalid_limit.status_code == 422


class FakeResearchService:
    def __init__(self, *, failure: MarketDataError | None = None) -> None:
        self.failure = failure
        self.requests = []

    def product_snapshot(self, identity):
        self.requests.append(identity)
        if self.failure is not None:
            raise self.failure
        bar = CanonicalBar(
            datetime(2025, 1, 2, 7, tzinfo=UTC),
            date(2025, 1, 2),
            Decimal("100"),
            Decimal("101"),
            Decimal("99"),
            Decimal("100"),
            Decimal("10"),
            Decimal("1000"),
            Decimal("20"),
        )
        return SimpleNamespace(
            symbol="jm",
            product_name="焦煤",
            sector="black",
            exchange="DCE",
            series_kind=SeriesKind.ACTUAL_DOMINANT,
            contract=None,
            as_of=date(2025, 1, 2),
            current_dominant="JM2509",
            metric_contract="JM2509",
            dominant_mapping_date=date(2025, 1, 2),
            metrics=SimpleNamespace(
                daily_trend="up",
                weekly_trend="neutral",
                position20=Decimal("0.5"),
                ema21_slope_bps=Decimal("1.25"),
                daily_range_break="above",
                distance_to_20d_high=Decimal("-0.1"),
                distance_to_20d_low=Decimal("0.2"),
                volume_ratio20=Decimal("2"),
                oi_change_1d=Decimal("0.1"),
                turnover_change_5d=Decimal("0.3"),
                atr14_percentile252=Decimal("0.8"),
            ),
            recent_daily=(bar,),
            quality_reasons=(),
        )


def test_product_research_api_supports_actual_dominant_and_continuous(monkeypatch) -> None:
    fake = FakeResearchService()
    monkeypatch.setattr("app.api.market.build_market_research_service", lambda _session: fake, raising=False)
    client = TestClient(app)

    actual = client.get(
        "/api/v1/market/research/product",
        params={"symbol": "jm", "series_kind": "actual_dominant"},
    )
    continuous = client.get(
        "/api/v1/market/research/product",
        params={"symbol": "jm", "series_kind": "continuous"},
    )

    assert actual.status_code == 200
    assert continuous.status_code == 200
    assert actual.json()["symbol"] == "jm"
    assert actual.json()["recent_daily"][0]["close"] == "100"
    assert actual.json()["ema21_slope_bps"] == "1.25"
    assert actual.json()["daily_range_break"] == "above"
    assert [item.series_kind.value for item in fake.requests] == ["actual_dominant", "continuous"]


def test_product_research_api_rejects_contract_without_contract(monkeypatch) -> None:
    monkeypatch.setattr("app.api.market.build_market_research_service", lambda _session: FakeResearchService(), raising=False)

    response = TestClient(app).get(
        "/api/v1/market/research/product",
        params={"symbol": "jm", "series_kind": "contract"},
    )

    assert response.status_code == 422


def test_product_research_api_maps_market_errors_without_internal_details(monkeypatch) -> None:
    monkeypatch.setattr(
        "app.api.market.build_market_research_service",
        lambda _session: FakeResearchService(failure=MarketDataError("QUERY_WINDOW_EMPTY")),
        raising=False,
    )

    response = TestClient(app).get(
        "/api/v1/market/research/product",
        params={"symbol": "jm", "series_kind": "actual_dominant"},
    )

    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "QUERY_WINDOW_EMPTY"}}


def test_market_research_api_retires_radar_attention_and_trend_focus() -> None:
    client = TestClient(app, raise_server_exceptions=False)

    assert client.get("/api/v1/market/research/radar").status_code == 404
    assert client.get("/api/v1/market/research/trend-focus").status_code == 404
    assert "/api/v1/market/research/radar" not in app.openapi()["paths"]
    assert "/api/v1/market/research/trend-focus" not in app.openapi()["paths"]


def test_hour_diagnosis_distinguishes_partial_minutes_and_unknown_partition():
    from datetime import timedelta
    from app.market_data.aggregation import SessionWindow
    from app.market_data.market_data_service import MarketDataService

    day = date(2026, 11, 30)
    start = datetime(2026, 11, 27, 13, tzinfo=UTC)
    end = start + timedelta(hours=1)
    missing = start + timedelta(minutes=17)
    bars = [CanonicalBar(start + timedelta(minutes=i), day, *([Decimal(1)] * 7))
            for i in range(1, 61) if i != 17]
    partitions = [object()]
    service = SimpleNamespace(
        session_windows=lambda **_: (SessionWindow(start, end),),
        expected_contract_replay_endpoints=lambda **_: ((end, day),),
        catalog=SimpleNamespace(partitions=lambda *_: partitions),
        _partition_bars=lambda _: bars,
    )
    args = dict(symbol="rb", contract="RB2701", trading_day=day, endpoint=missing, minute_input=True)
    result = MarketDataService.contract_hour_coverage(service, **args)
    assert (result["end"], result["first_missing"], result["missing"]) == (end, missing, [missing])
    assert len(result["verified"]) == 59
    partitions.clear()
    unknown = MarketDataService.contract_hour_coverage(service, **args)
    assert unknown["status"] == "partition_unavailable"
    assert unknown["first_missing"] is None and unknown["verified"] == unknown["missing"] == []


def test_only_completed_contract_daily_page_exposes_exchange_limits(monkeypatch):
    from dataclasses import replace

    class LimitService(FakeService):
        def query_page(self, request):
            result = super().query_page(request)
            bar = replace(result.bars[0], limit_up=Decimal("110"), limit_down=Decimal("90"))
            return replace(result, bars=(bar,))

    monkeypatch.setattr("app.api.market.build_market_data_service", lambda _session: LimitService())
    client = TestClient(app)
    for kind, frequency in (("contract", "1d"), ("actual_dominant", "1d"), ("contract", "1m")):
        params = {"series_kind": kind, "symbol": "jm", "frequency": frequency}
        if kind == "contract":
            params["contract"] = "JM2509"
        response = client.get("/api/v1/market/bars/page", params=params)
        assert response.status_code == 200
        bar = response.json()["bars"][0]
        if kind == "contract" and frequency == "1d":
            assert (bar["limit_up"], bar["limit_down"]) == ("110", "90")
        else:
            assert "limit_up" not in bar and "limit_down" not in bar
