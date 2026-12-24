"""Typed responses for the read-only Market API."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, model_validator


class MarketBarOut(BaseModel):
    bar_end: datetime
    trading_day: date
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    turnover: Decimal | None
    open_interest: Decimal | None
    limit_up: Decimal | None = Field(None, exclude_if=lambda value: value is None)
    limit_down: Decimal | None = Field(None, exclude_if=lambda value: value is None)
    source_bar_sha256: str | None = Field(None, exclude_if=lambda value: value is None)


class CoverageOut(BaseModel):
    start: datetime
    end: datetime


class ContractSegmentOut(BaseModel):
    contract: str
    start_trading_day: date
    end_trading_day: date


class MarketPageMetaOut(BaseModel):
    has_more_before: bool
    next_before: datetime | None


class MarketBarsPageResponse(BaseModel):
    request: dict[str, object]
    bars: list[MarketBarOut]
    canonical_coverage: CoverageOut | None
    page: MarketPageMetaOut
    resolved_contract_segments: list[ContractSegmentOut]


MarketChartStudyId = Literal[
    "ema10", "ema21", "ema60", "boll", "macd", "bdma", "bd", "classic_patterns", "subing_cross_volume",
]
MarketChartStudyPointStatus = Literal["READY", "WARMING", "UNKNOWN", "INVALID", "ERROR"]


class MarketChartStudyPointOut(BaseModel):
    status: MarketChartStudyPointStatus
    values: dict[str, FiniteFloat] | None
    diagnostic: str | None


class MarketChartStudyFeatureOut(BaseModel):
    calculation_anchor: datetime | None = Field(None, exclude_if=lambda value: value is None)
    study: MarketChartStudyId
    formula_version: str
    backend_version: str
    parameters_hash: str = Field(pattern=r"^[a-f0-9]{16}$")
    points: list[MarketChartStudyPointOut]


class MarketChartStudyBarOut(BaseModel):
    bar_end: datetime
    trading_day: date
    source: Literal["canonical", "completed_live"]
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    volume: Decimal
    source_bar_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")


class MarketChartStudySegmentOut(BaseModel):
    physical_contract: str
    segment_id: str
    calculation_anchor: datetime
    bars: list[MarketChartStudyBarOut]
    features: list[MarketChartStudyFeatureOut]


MarketChartStudyProfile = Literal["free", "htdy", "subing"]


class MarketPatternPointOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    bar_end: datetime
    trading_day: date
    price: FiniteFloat
    side: Literal["high", "low"]
    volume: FiniteFloat
    confirmation_bar_end: datetime | None
    confirmed_at: datetime | None
    available_at: datetime


class MarketPatternBoundaryOut(BaseModel):
    role: str
    side: Literal["up", "down"]
    start: MarketPatternPointOut
    end_price: FiniteFloat
    end_bar: datetime
    end_trading_day: date


class MarketPatternEventOut(BaseModel):
    pattern_id: str
    kind: str
    state: Literal["FORMING", "CANDIDATE", "CONFIRMED", "BREAKOUT", "RETEST", "INVALID"]
    reason: str
    bar_end: datetime
    confirmed_at: datetime
    available_at: datetime
    first_available_at: datetime
    physical_contract: str
    segment_id: str
    source_revision: str
    source: Literal["canonical", "completed_live"]
    points: list[MarketPatternPointOut]
    boundaries: list[MarketPatternBoundaryOut]
    boundary_role: str | None


class MarketPatternDisplayOut(BaseModel):
    formula_version: str
    backend_version: str
    parameters_hash: str
    status: MarketChartStudyPointStatus
    events: list[MarketPatternEventOut]


class MarketSubingPeriodOut(BaseModel):
    frequency: Literal["15m", "30m", "60m", "1d"]
    direction: Literal["UP", "DOWN", "FLAT", "UNKNOWN"]
    bar_end: datetime | None


class MarketSubingEventOut(BaseModel):
    bar_end: datetime
    trading_day: date
    physical_contract: str
    segment_id: str
    source_bar_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    open: FiniteFloat
    high: FiniteFloat
    low: FiniteFloat
    close: FiniteFloat
    cross: Literal["GOLDEN", "DEATH"]
    action: Literal["LONG", "SHORT", "REDUCE_LONG", "REDUCE_SHORT", "NEUTRAL"]
    volume: FiniteFloat
    previous_volume: FiniteFloat | None
    volume_ratio: FiniteFloat | None
    volume_tier: Literal[0, 1, 2, 3] | None
    ema21: FiniteFloat | None
    dif: FiniteFloat
    dea: FiniteFloat
    same_count: int = Field(ge=0, le=4)
    periods: list[MarketSubingPeriodOut] = Field(min_length=4, max_length=4)


class MarketSubingDisplayOut(BaseModel):
    formula_version: Literal["subing_cross_volume_v1"] = "subing_cross_volume_v1"
    status: Literal["READY", "WARMING", "UNKNOWN"]
    events: list[MarketSubingEventOut]
    bar_hashes: list[str] = Field(default_factory=list)
    live_bars: list[MarketChartStudyBarOut] = Field(default_factory=list)


class MarketChartStudyDisplayOut(BaseModel):
    schema_version: Literal["guiyi_market_chart_studies_v1"] = "guiyi_market_chart_studies_v1"
    result_schema_version: Literal["guiyi_feature_result_v1"] = "guiyi_feature_result_v1"
    symbol: str
    series_kind: Literal["contract", "actual_dominant", "continuous"]
    contract: str | None
    frequency: str
    as_of: datetime
    source_revision: str | None = Field(pattern=r"^[a-f0-9]{64}$")
    unavailable_reason: Literal["PHYSICAL_OWNER_REQUIRED"] | None
    segments: list[MarketChartStudySegmentOut]
    tail_unavailable_reason: str | None = None
    patterns: MarketPatternDisplayOut | None = Field(None, exclude_if=lambda value: value is None)
    subing_cross_volume: MarketSubingDisplayOut | None = Field(None, exclude_if=lambda value: value is None)


class MarketProgressResponse(BaseModel):
    phase: str
    trading_day: date | None
    contract: str | None = None
    status: Literal["historical", "waiting", "unknown", "source", "confirmation", "confirmed"]
    expected_end: datetime | None = None
    source_end: datetime | None = None
    source_received_at: datetime | None = None
    completed_end: datetime | None = None


class MarketReadStateResponse(BaseModel):
    symbol: str
    series_kind: str
    frequency: str
    operational: bool
    phase: str
    trading_day: date | None
    live_eligible: bool
    live_available: bool
    live_contract: str | None
    canonical_end: datetime | None
    after_market: dict[str, object]
    status_stream: bool = False
    canonical_revision: str | None = None
    canonical_trading_day: date | None = None
    canonical_contract: str | None = None


class DominantContractOut(BaseModel):
    product: str
    product_name: str
    sector: str
    exchange: str
    actual_contract: str
    dominant_mapping_date: date


class DominantContractListResponse(BaseModel):
    items: list[DominantContractOut]


class MarketProductDirectoryItem(BaseModel):
    product: str
    product_name: str
    exchange: str
    sector: str


class MarketProductDirectoryResponse(BaseModel):
    items: list[MarketProductDirectoryItem]


class PhysicalContractDirectoryItem(BaseModel):
    contract: str
    frequencies: list[str]


class PhysicalContractDirectoryResponse(BaseModel):
    symbol: str
    items: list[PhysicalContractDirectoryItem]


class ProductResearchResponse(BaseModel):
    quality_reasons: list[str] = Field(default_factory=list)
    symbol: str
    product_name: str
    sector: str
    exchange: str
    series_kind: str
    contract: str | None
    as_of: date
    current_dominant: str
    metric_contract: str | None
    dominant_mapping_date: date
    daily_trend: str
    weekly_trend: str
    position20: Decimal | None
    distance_to_20d_high: Decimal | None
    distance_to_20d_low: Decimal | None
    volume_ratio20: Decimal | None
    oi_change_1d: Decimal | None
    turnover_change_5d: Decimal | None
    atr14_percentile252: Decimal | None
    ema21_slope_bps: Decimal | None = None
    daily_range_break: Literal["above", "below", "inside"] | None = None
    hourly_trend: Literal["up", "down", "neutral", "unavailable"] | None = None
    hourly_trading_day: date | None = None
    hourly_bar_end: datetime | None = None
    recent_daily: list[MarketBarOut]


class MarketHomeSummaryOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    price_up_count: int
    price_down_count: int
    price_flat_count: int
    price_unavailable_count: int = Field(ge=0)
    daily_up_count: int
    daily_down_count: int
    daily_neutral_count: int
    daily_unavailable_count: int
    aligned_up_count: int
    aligned_down_count: int


class MarketHomeItemOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol: str
    product_name: str
    sector: str
    exchange: str
    actual_contract: str
    dominant_mapping_date: date
    data_as_of: date
    close: Decimal
    volume: Decimal | None = None
    open_interest: Decimal | None = None
    ema21_slope_bps: Decimal | None = None
    daily_range_break: Literal["above", "below", "inside"] | None = None
    price_change_1d: Decimal | None
    price_change_5d: Decimal | None
    volume_ratio20: Decimal | None
    oi_change_1d: Decimal | None
    atr14_percentile252: Decimal | None
    daily_trend: Literal["up", "down", "neutral", "unavailable"]
    weekly_trend: Literal["up", "down", "neutral", "unavailable"]
    reason_codes: list[str]


class MarketHomeSectorOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sector: str
    active_count: int
    participant_count: int
    median_price_change_1d: Decimal | None


class MarketHomeOverviewResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    projection_status: Literal["ready", "updating", "stale", "failed", "missing"] = "ready"

    status: Literal["ready", "degraded"]
    target_as_of: date
    data_as_of: date
    freshness: Literal["fresh", "stale", "unavailable"]
    active_count: int
    participant_count: int
    stale_count: int
    unavailable_count: int
    summary: MarketHomeSummaryOut
    items: list[MarketHomeItemOut]
    sectors: list[MarketHomeSectorOut]

    @model_validator(mode="after")
    def validate_price_summary_partition(self) -> "MarketHomeOverviewResponse":
        expected_counts = (
            sum(
                item.price_change_1d is not None and item.price_change_1d > 0
                for item in self.items
            ),
            sum(
                item.price_change_1d is not None and item.price_change_1d < 0
                for item in self.items
            ),
            sum(item.price_change_1d == 0 for item in self.items),
            sum(item.price_change_1d is None for item in self.items),
        )
        actual_counts = (
            self.summary.price_up_count,
            self.summary.price_down_count,
            self.summary.price_flat_count,
            self.summary.price_unavailable_count,
        )
        if self.participant_count != len(self.items) or actual_counts != expected_counts:
            raise ValueError("price summary does not match participants")
        return self
