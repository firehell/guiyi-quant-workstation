from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.market_data.domain import CanonicalBar, MarketSeriesPageResult
from app.market_data.market_data_service import DominantContractSummary
from app.market_data.market_research_service import MarketResearchService, ResearchSeriesIdentity
from app.market_data.research_metrics import calculate_research_metrics


def test_volume_ratio_excludes_current_bar() -> None:
    daily = _daily_bars(volumes=[Decimal("100")] * 20 + [Decimal("200")])

    result = calculate_research_metrics(daily, _weekly_bars(30))

    assert result.volume_ratio20 == Decimal("2")


def test_scanner_uses_prior_range_and_requires_ten_ready_ema_points() -> None:
    flat = _daily_bars(30, closes=[Decimal("100")] * 30)
    assert calculate_research_metrics(flat[:20], ()).daily_range_break is None
    assert calculate_research_metrics(flat[:29], ()).ema21_slope_bps is None
    ready = calculate_research_metrics(flat, ())
    assert ready.ema21_slope_bps == 0
    assert ready.daily_range_break == "inside"
    up = replace(flat[-1], close=Decimal("105"), high=Decimal("109"))
    down = replace(flat[-1], close=Decimal("95"), low=Decimal("91"))
    assert calculate_research_metrics((*flat[:-1], up), ()).daily_range_break == "above"
    assert calculate_research_metrics((*flat[:-1], down), ()).daily_range_break == "below"


def test_scanner_hourly_read_is_physical_and_pinned_to_daily_close() -> None:
    reference = _daily_bars(30)
    class Reader:
        def query_page_inclusive(self, request):
            assert request.contract == "JM2509" and request.frequency.value == "60m"
            assert request.before == reference[-2].bar_end
            return type("Page", (), {"bars": tuple(b for b in reference if b.bar_end <= request.before)})
    result = MarketResearchService(Reader()).hourly_snapshot(
        ResearchSeriesIdentity("jm", "contract", "JM2509"), reference[-2],
    )
    assert result == ("up", reference[-2].trading_day, reference[-2].bar_end)


def test_missing_latest_oi_is_unavailable_not_zero() -> None:
    daily = _daily_bars(30, open_interests=[Decimal("100")] * 29 + [None])

    result = calculate_research_metrics(daily, _weekly_bars(30))

    assert result.oi_change_1d is None


def test_no_trade_zero_price_breaks_generic_indicator_warmup() -> None:
    daily = _daily_bars(30)
    no_trade = replace(
        daily[-2], open=Decimal(0), high=Decimal(0),
        low=Decimal(0), close=Decimal(0), volume=Decimal(0),
        turnover=Decimal(0),
    )

    metrics = calculate_research_metrics(
        daily[:-2] + (no_trade, daily[-1]), _weekly_bars(30)
    )

    assert metrics.price_change_1d is None
    assert metrics.daily_trend == "unavailable"
    assert metrics.atr14_percentile252 is None


def test_returns_position_and_turnover_use_frozen_lookbacks() -> None:
    daily = _daily_bars(
        closes=[Decimal(str(value)) for value in range(100, 125)],
        highs=[Decimal(str(value)) for value in range(101, 126)],
        lows=[Decimal(str(value)) for value in range(99, 124)],
        turnovers=[Decimal("10")] * 24 + [Decimal("20")],
    )

    result = calculate_research_metrics(daily, _weekly_bars(30))

    assert result.price_change_1d == Decimal("0.008130081300813008130081301")
    assert result.price_change_5d == Decimal("0.042016806722689075630252101")
    assert result.position20 == Decimal("20") / Decimal("21")
    assert result.distance_to_20d_high == Decimal("-1") / Decimal("125")
    assert result.distance_to_20d_low == Decimal("0.192307692307692307692307692")
    assert result.turnover_change_5d == Decimal("1")


def test_trend_distinguishes_up_down_neutral_and_unavailable() -> None:
    assert calculate_research_metrics(_daily_bars(30), _weekly_bars(30)).daily_trend == "up"
    assert calculate_research_metrics(_daily_bars(30, descending=True), _weekly_bars(30)).daily_trend == "down"
    assert calculate_research_metrics(_daily_bars(22, closes=[Decimal("100")] * 22), _weekly_bars(30)).daily_trend == "neutral"
    assert calculate_research_metrics(_daily_bars(20), _weekly_bars(20)).daily_trend == "unavailable"


def test_zero_range_and_insufficient_history_are_unavailable() -> None:
    daily = _daily_bars(
        20,
        closes=[Decimal("100")] * 20,
        highs=[Decimal("100")] * 20,
        lows=[Decimal("100")] * 20,
    )

    result = calculate_research_metrics(daily, _weekly_bars(20))

    assert result.position20 is None
    assert result.distance_to_20d_high == Decimal("0")
    assert result.distance_to_20d_low == Decimal("0")
    assert result.price_change_5d == Decimal("0")
    assert result.volume_ratio20 is None
    assert result.atr14_percentile252 is None


def test_atr_percentile_uses_previous_ready_values_only() -> None:
    daily = _daily_bars(40, ranges=[Decimal("1")] * 39 + [Decimal("10")])

    result = calculate_research_metrics(daily, _weekly_bars(30))

    assert result.atr14_percentile252 == Decimal("1")


def test_product_snapshot_preserves_identity_and_uses_market_data_service_only() -> None:
    service = _FakeMarketDataService()

    snapshot = MarketResearchService(service).product_snapshot(
        ResearchSeriesIdentity("jm", "contract", "JM2509")
    )

    assert [(item.frequency.value, item.limit, item.contract) for item in service.requests] == [
        ("1d", 300, "JM2509"),
        ("1w", 80, "JM2509"),
    ]
    assert snapshot.symbol == "jm"
    assert snapshot.series_kind.value == "contract"
    assert snapshot.contract == "JM2509"
    assert snapshot.current_dominant == "JM2510"
    assert snapshot.product_name == "焦煤"
    assert snapshot.sector == "black"
    assert snapshot.as_of == date(2025, 1, 30)
    assert len(snapshot.recent_daily) == 30


def test_physical_scan_cannot_observe_a_newer_week_than_its_daily_close() -> None:
    reader = _FakeMarketDataService()
    identity = ResearchSeriesIdentity("jm", "contract", "JM2509")
    original = MarketResearchService(reader).product_snapshot(identity)
    reader.physical_calls = []
    reader.physical_weekly = reader.weekly
    future = _daily_bars(31, descending=True)[-1]
    reader.weekly += (future,)
    pinned = MarketResearchService(reader).product_snapshot(identity)
    assert pinned.metrics == original.metrics
    assert reader.physical_calls[0]["trading_day"] == original.as_of
    assert reader.physical_calls[0]["contract"] == identity.contract


def test_actual_dominant_research_metrics_use_target_owner_physical_history() -> None:
    service = _FakeMarketDataService()
    service.daily = _daily_bars(30)
    service.physical_daily = _daily_bars(
        30, closes=[Decimal(200 + index) for index in range(30)]
    )
    service.physical_weekly = _weekly_bars(30)
    service.physical_calls = []

    snapshot = MarketResearchService(service).product_snapshot(
        ResearchSeriesIdentity("jm", "actual_dominant")
    )

    assert snapshot.metrics.price_change_1d == Decimal(229) / Decimal(228) - 1
    assert snapshot.metric_contract == "JM2510"
    assert snapshot.recent_daily == service.daily
    assert [(call["contract"], call["frequency"].value) for call in service.physical_calls] == [
        ("JM2510", "1d"), ("JM2510", "1w"),
    ]


def _daily_bars(
    count: int = 30,
    *,
    closes: list[Decimal] | None = None,
    highs: list[Decimal] | None = None,
    lows: list[Decimal] | None = None,
    volumes: list[Decimal] | None = None,
    turnovers: list[Decimal | None] | None = None,
    open_interests: list[Decimal | None] | None = None,
    ranges: list[Decimal] | None = None,
    descending: bool = False,
) -> tuple[CanonicalBar, ...]:
    count = len(
        closes
        or highs
        or lows
        or volumes
        or turnovers
        or open_interests
        or ranges
        or [None] * count
    )
    start = date(2025, 1, 1)
    direction = -1 if descending else 1
    closes = closes or [Decimal("100") + Decimal(direction * index) for index in range(count)]
    ranges = ranges or [Decimal("2")] * count
    highs = highs or [close + bar_range / 2 for close, bar_range in zip(closes, ranges, strict=True)]
    lows = lows or [close - bar_range / 2 for close, bar_range in zip(closes, ranges, strict=True)]
    volumes = volumes or [Decimal("100")] * count
    turnovers = turnovers or [Decimal("1000")] * count
    open_interests = open_interests or [Decimal("100")] * count
    return tuple(
        CanonicalBar(
            datetime.combine(start + timedelta(days=index), datetime.min.time(), UTC),
            start + timedelta(days=index),
            close,
            high,
            low,
            close,
            volumes[index],
            turnovers[index],
            open_interests[index],
        )
        for index, (close, high, low) in enumerate(zip(closes, highs, lows, strict=True))
    )


def _weekly_bars(count: int) -> tuple[CanonicalBar, ...]:
    return _daily_bars(count)


class _FakeMarketDataService:
    def __init__(self) -> None:
        self.requests = []
        self.daily = _daily_bars(30)
        self.weekly = _weekly_bars(30)

    def query_page(self, request):
        self.requests.append(request)
        bars = self.daily if request.frequency.value == "1d" else self.weekly
        return MarketSeriesPageResult(
            request_identity={},
            bars=bars,
            canonical_coverage=(bars[0].bar_end, bars[-1].bar_end),
            has_more_before=False,
            next_before=None,
            resolved_contract_segments=(),
        )

    def list_latest_dominants(self):
        return (
            DominantContractSummary(
                symbol="jm",
                product_name="焦煤",
                sector="black",
                exchange="DCE",
                actual_contract="JM2510",
                dominant_mapping_date=date(2025, 1, 30),
            ),
        )

    def dominant_segment_for_day(self, symbol, trading_day):
        from app.market_data.market_data_service import DominantContractSegmentSummary
        return DominantContractSegmentSummary(
            symbol, "JM2510", trading_day, trading_day
        )

    def query_physical_bars_as_of(self, **kwargs):
        self.physical_calls.append(kwargs)
        return (
            self.physical_daily
            if kwargs["frequency"].value == "1d"
            else self.physical_weekly
        )


def test_board_verified_interruption_restarts_each_frequency_and_keeps_strict_reader() -> None:
    from types import SimpleNamespace

    import pytest
    from app.market_data.market_data_service import MarketDataError

    class Reader(_FakeMarketDataService):
        gap = 5
        fault = "PRICE_UNAVAILABLE"

        def query_page(self, request):
            raise MarketDataError(self.fault)

        def query_physical_daily_quality_as_of(self, **kwargs):
            assert kwargs == dict(symbol="jm", contract="JM2510", trading_day=date(2025, 1, 30), limit=300)
            return (self.daily[:self.gap] + self.daily[self.gap + 1:],
                    (SimpleNamespace(bar_end=self.daily[self.gap].bar_end),))

        def session_windows(self, **kwargs):
            return [SimpleNamespace(end=self.daily[-1].bar_end)]

        def query_contract_weekly_replay_quality(self, **kwargs):
            assert kwargs["cutoff"] == self.daily[-1].bar_end
            return self.weekly[:15] + self.weekly[16:], (SimpleNamespace(bar_end=self.weekly[15].bar_end),)

    reader = Reader()
    service = MarketResearchService(reader)
    identity = ResearchSeriesIdentity("jm", "contract", "JM2510")

    def day():
        return date(2025, 1, 30)

    with pytest.raises(MarketDataError, match="PRICE_UNAVAILABLE"):
        service.product_snapshot(identity)
    snapshot = service.board_snapshot(identity, day)
    assert snapshot.recent_daily == reader.daily[6:]
    assert snapshot.metrics == calculate_research_metrics(reader.daily[6:], reader.weekly[16:])
    assert snapshot.metrics.daily_trend == "up"
    assert snapshot.metrics.weekly_trend == "unavailable"
    assert set(snapshot.quality_reasons) == {"daily_price_interrupted", "weekly_price_interrupted", "weekly_rewarming"}
    reader.gap = 28
    short = service.board_snapshot(identity, day)
    assert short.metrics.volume_ratio20 is None and "daily_rewarming" in short.quality_reasons
    reader.gap = 29
    with pytest.raises(MarketDataError, match="PRICE_UNAVAILABLE"):
        service.board_snapshot(identity, day)
    with pytest.raises(MarketDataError, match="DOMINANT_CONTEXT_MISSING"):
        service.board_snapshot(ResearchSeriesIdentity("jm", "contract", "JM2509"), day)
    reader.fault = "BAR_IDENTITY_CONFLICT"
    with pytest.raises(MarketDataError, match="BAR_IDENTITY_CONFLICT"):
        service.board_snapshot(identity, day)
