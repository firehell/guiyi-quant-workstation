"""Product Workspace 所需的单品种只读研究快照。"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime

from app.market_data.domain import BarFrequency, CanonicalBar, SeriesKind, SeriesPageQuery
from app.market_data.market_data_service import MarketDataError, MarketDataService
from app.market_data.errors import InfrastructureError
from app.market_data.market_home_overview import (
    MarketHomeOverviewError, _query_weekly_through_target, after_interruption, home_quality_reasons,
)
from app.market_data.research_metrics import ResearchMetrics, Trend, calculate_research_metrics, completed_trend


@dataclass(frozen=True, slots=True)
class ResearchSeriesIdentity:
    """Research API 的图表 identity；复用历史查询的同一契约校验。"""

    symbol: str
    series_kind: SeriesKind
    contract: str | None = None

    def __post_init__(self) -> None:
        request = SeriesPageQuery(
            series_kind=self.series_kind,
            symbol=self.symbol,
            frequency=BarFrequency.D1,
            contract=self.contract,
            limit=300,
        )
        object.__setattr__(self, "symbol", request.symbol)
        object.__setattr__(self, "series_kind", request.series_kind)
        object.__setattr__(self, "contract", request.contract)


@dataclass(frozen=True, slots=True)
class ProductResearchSnapshot:
    """单个图表 identity 的 P0 研究读模型。"""

    symbol: str
    product_name: str
    sector: str
    exchange: str
    series_kind: SeriesKind
    contract: str | None
    as_of: date
    current_dominant: str
    dominant_mapping_date: date
    metrics: ResearchMetrics
    recent_daily: tuple[CanonicalBar, ...]
    metric_contract: str | None
    quality_reasons: tuple[str, ...] = ()


class MarketResearchService:
    """只读组合 MarketDataService 结果，不接触 provider、Redis 或写路径。"""

    def __init__(self, market_data: MarketDataService) -> None:
        self._market_data = market_data

    def hourly_snapshot(self, identity: ResearchSeriesIdentity, daily: CanonicalBar) -> tuple[Trend, date | None, datetime | None]:
        if identity.series_kind is not SeriesKind.CONTRACT:
            raise MarketDataError("PHYSICAL_CONTRACT_REQUIRED")
        bars = self._market_data.query_page_inclusive(SeriesPageQuery(
            SeriesKind.CONTRACT, identity.symbol, BarFrequency.H1, before=daily.bar_end,
            limit=300, contract=identity.contract,
        )).bars
        if not bars or bars[-1].trading_day != daily.trading_day:
            return "unavailable", None, None
        return completed_trend(bars), bars[-1].trading_day, bars[-1].bar_end

    def board_snapshot(
        self, identity: ResearchSeriesIdentity, completed_day: Callable[[], date],
    ) -> ProductResearchSnapshot:
        """Only the watch board opts into verified source interruptions."""
        if identity.series_kind is not SeriesKind.CONTRACT or not identity.contract:
            raise MarketDataError("PHYSICAL_CONTRACT_REQUIRED")
        try:
            return self.product_snapshot(identity)
        except MarketDataError as exc:
            if exc.code != "PRICE_UNAVAILABLE":
                raise
        market = self._market_data
        symbol, contract = identity.symbol, identity.contract
        try:
            day = completed_day()
            dominant = next((d for d in market.list_latest_dominants() if d.symbol == symbol), None)
            if (not dominant or dominant.actual_contract != contract or day > dominant.dominant_mapping_date
                    or market.dominant_segment_for_day(symbol, day).contract != contract):
                raise MarketDataError("DOMINANT_CONTEXT_MISSING")
            bars, gaps = market.query_physical_daily_quality_as_of(
                symbol=symbol, contract=contract, trading_day=day, limit=300,
            )
            daily = after_interruption(bars, gaps)
            if not daily or daily[-1].trading_day != day:
                raise MarketDataError("PRICE_UNAVAILABLE")
            weeks, weekly_gaps, reasons = _query_weekly_through_target(
                market, symbol=symbol, contract=contract, target_as_of=day, limit=80,
            )
        except (InfrastructureError, MarketHomeOverviewError) as exc:
            raise MarketDataError("MARKET_HOME_DATA_INTEGRITY_ERROR") from exc
        if not gaps and not weekly_gaps:
            raise MarketDataError("PRICE_UNAVAILABLE")
        weekly = after_interruption(weeks, weekly_gaps)
        if weekly and weekly[-1].bar_end > daily[-1].bar_end:
            raise MarketDataError("MARKET_HOME_DATA_INTEGRITY_ERROR")
        metrics = calculate_research_metrics(daily, weekly)
        return ProductResearchSnapshot(
            symbol=symbol, product_name=dominant.product_name, sector=dominant.sector,
            exchange=dominant.exchange, series_kind=identity.series_kind, contract=contract,
            as_of=day, current_dominant=dominant.actual_contract,
            dominant_mapping_date=dominant.dominant_mapping_date, metrics=metrics,
            recent_daily=daily[-80:], metric_contract=contract,
            quality_reasons=home_quality_reasons(metrics, bool(gaps), bool(weekly_gaps), reasons),
        )

    def product_snapshot(self, identity: ResearchSeriesIdentity) -> ProductResearchSnapshot:
        daily = self._market_data.query_page(
            SeriesPageQuery(
                identity.series_kind,
                identity.symbol,
                BarFrequency.D1,
                limit=300,
                contract=identity.contract,
            )
        ).bars
        weekly = self._market_data.query_page(
            SeriesPageQuery(
                identity.series_kind,
                identity.symbol,
                BarFrequency.W1,
                limit=80,
                contract=identity.contract,
            )
        ).bars
        if not daily:
            raise MarketDataError("QUERY_WINDOW_EMPTY")
        dominant = next(
            (item for item in self._market_data.list_latest_dominants() if item.symbol == identity.symbol),
            None,
        )
        if dominant is None:
            raise MarketDataError("DOMINANT_CONTEXT_MISSING")
        metric_daily, metric_weekly = daily, weekly
        metric_contract = identity.contract
        if identity.series_kind is SeriesKind.ACTUAL_DOMINANT:
            owner = self._market_data.dominant_segment_for_day(
                identity.symbol, daily[-1].trading_day
            )
            metric_contract = owner.contract
            metric_daily = self._market_data.query_physical_bars_as_of(
                symbol=identity.symbol,
                contract=owner.contract,
                frequency=BarFrequency.D1,
                trading_day=daily[-1].trading_day,
                limit=300,
            )
            metric_weekly = self._market_data.query_physical_bars_as_of(
                symbol=identity.symbol,
                contract=owner.contract,
                frequency=BarFrequency.W1,
                trading_day=daily[-1].trading_day,
                limit=80,
            )
        elif identity.series_kind is SeriesKind.CONTRACT and weekly and weekly[-1].bar_end > daily[-1].bar_end:
            metric_weekly = self._market_data.query_physical_bars_as_of(
                symbol=identity.symbol, contract=identity.contract, frequency=BarFrequency.W1,
                trading_day=daily[-1].trading_day, limit=80,
            )
        metric_weekly = tuple(bar for bar in metric_weekly if bar.bar_end <= daily[-1].bar_end)
        return ProductResearchSnapshot(
            symbol=identity.symbol,
            product_name=dominant.product_name,
            sector=dominant.sector,
            exchange=dominant.exchange,
            series_kind=identity.series_kind,
            contract=identity.contract,
            as_of=daily[-1].trading_day,
            current_dominant=dominant.actual_contract,
            dominant_mapping_date=dominant.dominant_mapping_date,
            metrics=calculate_research_metrics(metric_daily, metric_weekly),
            recent_daily=tuple(daily[-80:]),
            metric_contract=metric_contract,
        )
