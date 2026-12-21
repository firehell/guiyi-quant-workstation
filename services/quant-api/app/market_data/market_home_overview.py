"""Read-only completed D1/W1 overview for the Market home page."""

from __future__ import annotations

from app.read_timings import timed

import json
from collections import defaultdict
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256
from statistics import median
from typing import Literal, cast

from app.market_data.domain import (
    CanonicalBar,
    normalize_contract_for_symbol,
)
from app.market_data.errors import InfrastructureError
from app.market_data.market_data_service import (
    DominantContractSummary,
    MarketDataError,
    MarketDataService,
)
from app.market_data.product_retirement import normalize_symbol
from app.market_data.product_taxonomy import ProductTaxonomyEntry
from app.market_data.research_metrics import RangeBreak, ResearchMetrics, Trend, calculate_research_metrics
from app.market_data.newow.snapshot_cache import SnapshotCache
from app.market_data.source_quality import SourceQualityFact
from app.market_data.weekly_quality import (
    WEEKLY_SOURCE_CLASSIFICATION_VERSION_V2, WeeklySourceInterruption,
)


MarketHomeStatus = Literal["ready", "degraded"]
MarketHomeFreshness = Literal["fresh", "stale", "unavailable"]
METRIC_POLICY_VERSION = "physical_owner_quality_scan_v6"

# Results only: every caller first reads current owner, complete D1/W1 and
# quality facts through MDS. TTL bounds retention, never proves authority.
_METRIC_CACHE = SnapshotCache(max_entries=120, max_bytes=32 * 1024 * 1024)


class MarketHomeOverviewError(RuntimeError):
    """Public-safe failure for a structurally invalid Market Home snapshot."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(code)


@dataclass(frozen=True, slots=True)
class MarketHomeAuthorityIdentity:
    target_as_of: date
    authority_digest: str


@dataclass(frozen=True, slots=True)
class MarketHomeItem:
    symbol: str
    product_name: str
    sector: str
    exchange: str
    actual_contract: str
    dominant_mapping_date: date
    data_as_of: date
    close: Decimal
    price_change_1d: Decimal | None
    price_change_5d: Decimal | None
    volume_ratio20: Decimal | None
    oi_change_1d: Decimal | None
    atr14_percentile252: Decimal | None
    daily_trend: Trend
    weekly_trend: Trend
    reason_codes: tuple[str, ...]
    volume: Decimal | None = None
    open_interest: Decimal | None = None
    ema21_slope_bps: Decimal | None = None
    daily_range_break: RangeBreak | None = None


@dataclass(frozen=True, slots=True)
class MarketHomeSummary:
    price_up_count: int
    price_down_count: int
    price_flat_count: int
    price_unavailable_count: int
    daily_up_count: int
    daily_down_count: int
    daily_neutral_count: int
    daily_unavailable_count: int
    aligned_up_count: int
    aligned_down_count: int


@dataclass(frozen=True, slots=True)
class MarketHomeSectorSummary:
    sector: str
    active_count: int
    participant_count: int
    median_price_change_1d: Decimal | None


@dataclass(frozen=True, slots=True)
class MarketHomeOverviewSnapshot:
    status: MarketHomeStatus
    target_as_of: date
    data_as_of: date
    freshness: MarketHomeFreshness
    active_count: int
    participant_count: int
    stale_count: int
    unavailable_count: int
    summary: MarketHomeSummary
    items: tuple[MarketHomeItem, ...]
    sectors: tuple[MarketHomeSectorSummary, ...]


class MarketHomeOverviewService:
    """Build one completed D1/W1 read snapshot without external side effects."""

    def __init__(
        self,
        *,
        market_data: MarketDataService,
        products: tuple[str, ...],
        taxonomy: Mapping[str, ProductTaxonomyEntry],
        latest_complete_day: Callable[[tuple[str, ...]], date],
    ) -> None:
        normalized_products = _validated_products(products)
        normalized_taxonomy = dict(taxonomy)
        if set(normalized_taxonomy) != set(normalized_products):
            raise MarketHomeOverviewError("MARKET_HOME_TAXONOMY_INVALID")
        self._market_data = market_data
        self._products = normalized_products
        self._taxonomy = normalized_taxonomy
        self._latest_complete_day = latest_complete_day

    def authority_identity(self) -> MarketHomeAuthorityIdentity:
        records = [
            {
                "symbol": symbol,
                "name": self._taxonomy[symbol].name,
                "sector": self._taxonomy[symbol].sector,
            }
            for symbol in self._products
        ]
        encoded = json.dumps(
            {"metric_policy_version": METRIC_POLICY_VERSION, "products": records},
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        return MarketHomeAuthorityIdentity(
            target_as_of=self._target_as_of(),
            authority_digest=sha256(encoded).hexdigest(),
        )

    @timed("read")
    def snapshot(self) -> MarketHomeOverviewSnapshot:
        target_as_of = self._target_as_of()
        dominants = _dominants_by_symbol(
            self._market_data.list_latest_dominants(), self._products
        )

        items: list[MarketHomeItem] = []
        stale_count = 0
        unavailable_count = 0
        for symbol in self._products:
            try:
                owner = self._market_data.dominant_segment_for_day(
                    symbol, target_as_of
                )
            except MarketDataError as exc:
                raise MarketHomeOverviewError(
                    "MARKET_HOME_DOMINANT_CONTEXT_INVALID"
                ) from exc
            daily, gaps, history_missing = _daily_inputs(
                self._market_data, symbol=symbol, contract=owner.contract,
                target_as_of=target_as_of,
            )
            checked_daily = daily
            daily = _through_target(daily, target_as_of)
            daily = after_interruption(daily, gaps)
            if not daily:
                unavailable_count += 1
                continue
            if daily[-1].trading_day != target_as_of:
                stale_count += 1
                continue
            weekly, weekly_gaps, weekly_reasons = _query_weekly_through_target(
                self._market_data,
                symbol=symbol,
                contract=owner.contract,
                limit=80,
                target_as_of=target_as_of,
            )
            metric_key = sha256(repr((
                METRIC_POLICY_VERSION, symbol, target_as_of, owner,
                dominants[symbol], self._taxonomy[symbol], checked_daily,
                gaps, history_missing, weekly, weekly_gaps, weekly_reasons,
            )).encode("utf-8")).hexdigest()

            @timed("compute")
            def calculate() -> ResearchMetrics:
                cached = _METRIC_CACHE.get(metric_key, ("metrics",))
                if cached is not None:
                    return cast(ResearchMetrics, cached)
                weekly_input = after_interruption(weekly, weekly_gaps)
                value = calculate_research_metrics(() if history_missing else daily, weekly_input)
                _METRIC_CACHE.put(metric_key, ("metrics",), value)
                return value

            metrics = _METRIC_CACHE.calculations.execute(
                metric_key, lambda _cancelled: calculate(),
            )
            quality_reasons = home_quality_reasons(
                metrics, bool(gaps), bool(weekly_gaps), weekly_reasons, history_missing,
            )
            dominant = dominants[symbol]
            taxonomy = self._taxonomy[symbol]
            items.append(
                MarketHomeItem(
                    symbol=symbol,
                    product_name=taxonomy.name,
                    sector=taxonomy.sector,
                    exchange=dominant.exchange,
                    actual_contract=owner.contract,
                    dominant_mapping_date=target_as_of,
                    data_as_of=target_as_of,
                    close=daily[-1].close,
                    volume=daily[-1].volume,
                    open_interest=daily[-1].open_interest,
                    ema21_slope_bps=metrics.ema21_slope_bps,
                    daily_range_break=metrics.daily_range_break,
                    price_change_1d=metrics.price_change_1d,
                    price_change_5d=metrics.price_change_5d,
                    volume_ratio20=metrics.volume_ratio20,
                    oi_change_1d=metrics.oi_change_1d,
                    atr14_percentile252=metrics.atr14_percentile252,
                    daily_trend=metrics.daily_trend,
                    weekly_trend=metrics.weekly_trend,
                    reason_codes=_reason_codes(metrics) + quality_reasons,
                )
            )

        return MarketHomeOverviewSnapshot(
            status="ready" if not stale_count and not unavailable_count else "degraded",
            target_as_of=target_as_of,
            data_as_of=target_as_of,
            freshness=(
                "unavailable"
                if unavailable_count
                else "stale" if stale_count else "fresh"
            ),
            active_count=len(self._products),
            participant_count=len(items),
            stale_count=stale_count,
            unavailable_count=unavailable_count,
            summary=_summary(items),
            items=tuple(items),
            sectors=_sector_summaries(self._products, self._taxonomy, items),
        )

    def _target_as_of(self) -> date:
        try:
            return self._latest_complete_day(self._products)
        except InfrastructureError as exc:
            raise MarketHomeOverviewError(
                "MARKET_HOME_TARGET_AS_OF_UNAVAILABLE"
            ) from exc


def _validated_products(products: tuple[str, ...]) -> tuple[str, ...]:
    if not products or any(not isinstance(product, str) for product in products):
        raise MarketHomeOverviewError("MARKET_HOME_UNIVERSE_INVALID")
    normalized = tuple(normalize_symbol(product) for product in products)
    if (
        any(not product for product in normalized)
        or normalized != products
        or len(set(normalized)) != len(normalized)
    ):
        raise MarketHomeOverviewError("MARKET_HOME_UNIVERSE_INVALID")
    return normalized


def _dominants_by_symbol(
    dominants: tuple[DominantContractSummary, ...], products: tuple[str, ...]
) -> dict[str, DominantContractSummary]:
    result: dict[str, DominantContractSummary] = {}
    for item in dominants:
        if (
            item.symbol not in products
            or item.symbol in result
            or not _valid_dominant_identity(item)
        ):
            raise MarketHomeOverviewError("MARKET_HOME_DOMINANT_CONTEXT_INVALID")
        result[item.symbol] = item
    if set(result) != set(products):
        raise MarketHomeOverviewError("MARKET_HOME_DOMINANT_CONTEXT_INVALID")
    return result


def _valid_dominant_identity(item: DominantContractSummary) -> bool:
    return (
        isinstance(item.exchange, str)
        and bool(item.exchange.strip())
        and isinstance(item.actual_contract, str)
        and normalize_contract_for_symbol(item.symbol, item.actual_contract)
        == item.actual_contract
        and isinstance(item.dominant_mapping_date, date)
    )


def _through_target(
    bars: tuple[CanonicalBar, ...], target_as_of: date
) -> tuple[CanonicalBar, ...]:
    return tuple(bar for bar in bars if bar.trading_day <= target_as_of)


def _daily_inputs(
    market_data: MarketDataService, *, symbol: str, contract: str, target_as_of: date,
) -> tuple[tuple[CanonicalBar, ...], tuple[SourceQualityFact, ...], bool]:
    try:
        bars, gaps = market_data.query_physical_daily_quality_union_as_of(
            symbol=symbol, contract=contract, trading_day=target_as_of, limit=300,
        )
        return bars, gaps, False
    except MarketDataError as exc:
        if exc.code == "QUERY_WINDOW_EMPTY":
            return (), (), False
        if not _missing_history(exc):
            raise MarketHomeOverviewError("MARKET_HOME_DATA_INTEGRITY_ERROR") from exc
    # A separate one-endpoint quote contract does not satisfy the history
    # contract. Its Bar must never seed any daily metric after history failed.
    try:
        bars, gaps = market_data.query_physical_daily_quality_union_as_of(
            symbol=symbol, contract=contract, trading_day=target_as_of, limit=1,
        )
        return bars, gaps, True
    except MarketDataError as exc:
        if exc.code == "QUERY_WINDOW_EMPTY" or _missing_history(exc):
            return (), (), True
        raise MarketHomeOverviewError("MARKET_HOME_DATA_INTEGRITY_ERROR") from exc


def _missing_history(exc: MarketDataError) -> bool:
    return exc.code == exc.reason == "DATASET_OR_PARTITION_MISSING"


def _query_weekly_through_target(
    market_data: MarketDataService,
    *,
    symbol: str,
    contract: str,
    limit: int,
    target_as_of: date,
) -> tuple[tuple[CanonicalBar, ...], tuple[WeeklySourceInterruption, ...], tuple[str, ...]]:
    try:
        cutoff = max(window.end for window in market_data.session_windows(
            symbol=symbol, trading_day=target_as_of,
        ))
        bars, gaps = market_data.query_contract_weekly_replay_quality(
            symbol=symbol, contract=contract, through=target_as_of, cutoff=cutoff,
            classification_version=WEEKLY_SOURCE_CLASSIFICATION_VERSION_V2,
        )
    except MarketDataError as exc:
        if exc.code == "QUERY_WINDOW_EMPTY":
            return (), (), ()
        if _missing_history(exc) or (
            exc.code == "CONTRACT_REPLAY_COVERAGE_UNAVAILABLE"
            and exc.reason in {"DATASET_OR_PARTITION_MISSING", "REPLAY_ENDPOINTS_MISSING", "REPLAY_PREFIX_MISSING"}
        ):
            return (), (), ("weekly_history_unavailable",)
        if exc.code == "PRICE_UNAVAILABLE":
            return (), (), ("weekly_price_unavailable",)
        raise MarketHomeOverviewError("MARKET_HOME_DATA_INTEGRITY_ERROR") from exc
    # Validate the full lifecycle above before retaining the bounded metric window.
    endpoints = sorted({bar.bar_end for bar in bars} | {gap.bar_end for gap in gaps})
    selected = set(endpoints[-limit:])
    return (
        tuple(bar for bar in bars if bar.bar_end in selected),
        tuple(gap for gap in gaps if gap.bar_end in selected),
        (),
    )


def after_interruption(
    bars: tuple[CanonicalBar, ...], gaps: tuple[SourceQualityFact | WeeklySourceInterruption, ...],
) -> tuple[CanonicalBar, ...]:
    if not gaps:
        return bars
    boundary = max(gap.bar_end for gap in gaps)
    return tuple(bar for bar in bars if bar.bar_end > boundary)


def home_quality_reasons(
    metrics: ResearchMetrics, daily_interrupted: bool, weekly_interrupted: bool,
    weekly_reasons: tuple[str, ...], history_missing: bool = False,
) -> tuple[str, ...]:
    quality_reasons = weekly_reasons
    if weekly_interrupted:
        quality_reasons += ("weekly_price_interrupted",)
        if metrics.weekly_trend == "unavailable":
            quality_reasons += ("weekly_rewarming",)
    if history_missing:
        quality_reasons += ("daily_history_unavailable",)
    if daily_interrupted:
        quality_reasons += ("daily_price_interrupted",)
        if metrics.daily_trend == "unavailable":
            quality_reasons += ("daily_rewarming",)
    return quality_reasons


def _reason_codes(metrics) -> tuple[str, ...]:
    values: list[str] = []
    if metrics.price_change_1d is not None:
        if metrics.price_change_1d > 0:
            values.append("price_up")
        elif metrics.price_change_1d < 0:
            values.append("price_down")
    if metrics.volume_ratio20 is not None and metrics.volume_ratio20 > 1:
        values.append("volume_expansion")
    if metrics.oi_change_1d is not None:
        if metrics.oi_change_1d > 0:
            values.append("oi_increase")
        elif metrics.oi_change_1d < 0:
            values.append("oi_decrease")
    values.append(f"daily_{metrics.daily_trend}")
    values.append(f"weekly_{metrics.weekly_trend}")
    if metrics.daily_trend == metrics.weekly_trend == "up":
        values.append("periods_aligned_up")
    elif metrics.daily_trend == metrics.weekly_trend == "down":
        values.append("periods_aligned_down")
    return tuple(values)


def _summary(items: list[MarketHomeItem]) -> MarketHomeSummary:
    return MarketHomeSummary(
        price_up_count=sum(
            item.price_change_1d is not None and item.price_change_1d > 0
            for item in items
        ),
        price_down_count=sum(
            item.price_change_1d is not None and item.price_change_1d < 0
            for item in items
        ),
        price_flat_count=sum(item.price_change_1d == 0 for item in items),
        price_unavailable_count=sum(
            item.price_change_1d is None for item in items
        ),
        daily_up_count=sum(item.daily_trend == "up" for item in items),
        daily_down_count=sum(item.daily_trend == "down" for item in items),
        daily_neutral_count=sum(item.daily_trend == "neutral" for item in items),
        daily_unavailable_count=sum(
            item.daily_trend == "unavailable" for item in items
        ),
        aligned_up_count=sum(
            item.daily_trend == item.weekly_trend == "up" for item in items
        ),
        aligned_down_count=sum(
            item.daily_trend == item.weekly_trend == "down" for item in items
        ),
    )


def _sector_summaries(
    products: tuple[str, ...],
    taxonomy: Mapping[str, ProductTaxonomyEntry],
    items: list[MarketHomeItem],
) -> tuple[MarketHomeSectorSummary, ...]:
    ordered_sectors = tuple(dict.fromkeys(taxonomy[symbol].sector for symbol in products))
    active_by_sector: dict[str, int] = defaultdict(int)
    participants_by_sector: dict[str, list[MarketHomeItem]] = defaultdict(list)
    for symbol in products:
        active_by_sector[taxonomy[symbol].sector] += 1
    for item in items:
        participants_by_sector[item.sector].append(item)
    return tuple(
        MarketHomeSectorSummary(
            sector=sector,
            active_count=active_by_sector[sector],
            participant_count=len(participants_by_sector[sector]),
            median_price_change_1d=_median_change(participants_by_sector[sector]),
        )
        for sector in ordered_sectors
    )


def _median_change(items: list[MarketHomeItem]) -> Decimal | None:
    values = [
        item.price_change_1d for item in items if item.price_change_1d is not None
    ]
    return Decimal(str(median(values))) if values else None
