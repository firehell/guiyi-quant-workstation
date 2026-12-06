"""Product Workspace 所需的单品种只读研究快照。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime

from app.market_data.domain import BarFrequency, CanonicalBar, SeriesKind, SeriesPageQuery
from app.market_data.market_data_service import MarketDataError, MarketDataService
from app.market_data.market_home_overview import (
    MarketHomeOverviewError, completed_segment, query_weekly_through_target,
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

    def product_snapshot(
        self, identity: ResearchSeriesIdentity, *, home_display: bool = False,
    ) -> ProductResearchSnapshot:
        try:
            return self._strict_product_snapshot(identity)
        except MarketDataError as exc:
            if (
                not home_display or identity.series_kind is not SeriesKind.CONTRACT
                or exc.code not in {"PRICE_UNAVAILABLE", "SOURCE_QUALITY_CLASSIFICATION_UNSUPPORTED"}
            ):
                raise
        return self._home_quality_snapshot(identity)

    def _home_quality_snapshot(self, identity: ResearchSeriesIdentity) -> ProductResearchSnapshot:
        contract = identity.contract
        assert contract is not None
        # Pin the read to the latest strictly verified price endpoint. The
        # one-bar read supplies the cutoff, never the promised metric history.
        latest = self._market_data.query_page(SeriesPageQuery(
            SeriesKind.CONTRACT, identity.symbol, BarFrequency.D1, contract=contract, limit=1,
        )).bars
        if not latest:
            raise MarketDataError("QUERY_WINDOW_EMPTY")
        day = latest[-1].trading_day
        daily, daily_gaps = self._market_data.query_physical_daily_quality_union_as_of(
            symbol=identity.symbol, contract=contract, trading_day=day, limit=300,
        )
        if not daily or daily[-1] != latest[-1]:
            raise MarketDataError("BAR_IDENTITY_CONFLICT")
        try:
            weekly, weekly_gaps, reasons = query_weekly_through_target(
                self._market_data, symbol=identity.symbol, contract=contract,
                target_as_of=day, limit=80,
            )
        except MarketHomeOverviewError as exc:
            raise MarketDataError(exc.code) from exc
        daily = completed_segment(daily, daily_gaps)
        weekly = completed_segment(weekly, weekly_gaps)
        if not daily:
            raise MarketDataError("PRICE_UNAVAILABLE")
        metrics = calculate_research_metrics(daily, weekly)
        if daily_gaps:
            reasons += ("daily_price_interrupted",)
            if metrics.daily_trend == "unavailable":
                reasons += ("daily_rewarming",)
        if weekly_gaps:
            reasons += ("weekly_price_interrupted",)
            if metrics.weekly_trend == "unavailable":
                reasons += ("weekly_rewarming",)
        return self._snapshot(identity, daily, metrics, contract, reasons)

    def _strict_product_snapshot(self, identity: ResearchSeriesIdentity) -> ProductResearchSnapshot:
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
        return self._snapshot(
            identity, daily, calculate_research_metrics(metric_daily, metric_weekly), metric_contract,
        )

    def _snapshot(
        self, identity: ResearchSeriesIdentity, daily: tuple[CanonicalBar, ...],
        metrics: ResearchMetrics, metric_contract: str | None, reasons: tuple[str, ...] = (),
    ) -> ProductResearchSnapshot:
        dominant = next(
            (item for item in self._market_data.list_latest_dominants() if item.symbol == identity.symbol),
            None,
        )
        if dominant is None:
            raise MarketDataError("DOMINANT_CONTEXT_MISSING")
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
            metrics=metrics,
            recent_daily=tuple(daily[-80:]),
            metric_contract=metric_contract,
            quality_reasons=reasons,
        )
