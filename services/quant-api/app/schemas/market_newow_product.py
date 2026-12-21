"""Typed wire models for the sectioned Newow product endpoint."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, FiniteFloat, model_serializer, model_validator


ProductFrequencyValue = Literal["1w", "1d", "60m", "1m", "5m", "15m", "30m"]
ProductStrategyValue = Literal["trend", "oscillation", "main_rise"]
ReferenceModeValue = Literal[
    "page_ordinary", "page_ideal", "closed", "holding", "theoretical",
    "fusion_page_ordinary", "fusion_page_ideal", "fusion_closed",
    "fusion_holding", "fusion_theoretical",
]
RuntimeStatusValue = Literal[
    "ready", "warming", "unavailable", "not_applicable", "evidence_required"
]
EvidenceStatusValue = Literal[
    "ACTIVE_CODE_VERIFIED",
    "RESEARCH_EVIDENCE_ONLY",
    "EVIDENCE_REQUIRED",
    "OUT_OF_SCOPE",
]
MainStateValue = Literal["BUILD", "HOLD", "CLEAR", "FLAT", "UNAVAILABLE"]
ReferenceModelVersionValue = Literal[
    "newow_marker_reference_zero_cost_v4", "newow_trueup_reference_zero_cost_v1",
    "newow_gap_fill_reference_zero_cost_v1",
]
FuturesAdaptationVersionValue = Literal[
    "newow_futures_quality_segment_v3",
    "newow_futures_daily_quality_segment_v4",
    "newow_futures_weekly_quality_segment_v1",
    "newow_futures_weekly_quality_segment_v2",
]
InputQualityPolicyValue = Literal[
    "newow_input_quality_v1", "newow_daily_input_quality_v2", "newow_weekly_input_quality_v2"
]


class _Out(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProductFeatureStatusOut(_Out):
    status: RuntimeStatusValue
    evidence_status: EvidenceStatusValue
    reason_code: str | None


class ProductIdentityOut(_Out):
    product: str
    strategy: ProductStrategyValue
    frequency: ProductFrequencyValue
    series_kind: Literal["actual_dominant"]
    profile_id: str
    formula_versions: list[str]
    input_quality_policy: InputQualityPolicyValue | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )


class SharedInputProofOut(_Out):
    schema_version: Literal["newow_shared_input_proof_v1"]
    market_input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    auxiliary_input_sha256: str | None = Field(pattern=r"^[0-9a-f]{64}$")


class ProductMetaOut(_Out):
    schema_version: Literal["newow_product_detail_v4"]
    identity: ProductIdentityOut
    as_of: datetime
    read_at: datetime
    input_content_sha256: str
    data_revision_identity: str | None
    snapshot_token: str | None
    reference_model_version: ReferenceModelVersionValue
    futures_adaptation_version: FuturesAdaptationVersionValue
    shared_input_proof: SharedInputProofOut | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )


class ProductBarOut(_Out):
    bar_end: datetime
    trading_day: date
    open: str
    high: str
    low: str
    close: str
    volume: int
    open_interest: int | None
    physical_contract: str
    segment_id: str
    calculation_segment_id: str
    source_identity: str
    observation_eligible: bool
    completed: Literal[True]


class ProductActionOut(_Out):
    signal_id: str
    kind: Literal["BUILD", "CLEAR"]
    bar_end: datetime
    trading_day: date
    reference_price: str
    anchor_price: str | None = None
    physical_contract: str
    segment_id: str
    calculation_segment_id: str
    related_build_id: str | None
    trade_eligibility: Literal[
        "ELIGIBLE",
        "WARMUP_ONLY",
        "NO_ELIGIBLE_ENTRY",
        "INITIAL_CLEAR_NO_ENTRY",
    ]
    sequence: int

    @model_validator(mode="after")
    def validate_initial_clear_without_entry(self) -> ProductActionOut:
        if self.trade_eligibility == "INITIAL_CLEAR_NO_ENTRY" and (
            self.kind != "CLEAR"
            or self.related_build_id is not None
            or self.sequence != 0
        ):
            raise ValueError("INITIAL_CLEAR_NO_ENTRY has invalid action fields")
        return self


class ProductHintOut(_Out):
    hint_id: str
    kind: str
    bar_end: datetime
    known_at: datetime
    anchor_price: str | None
    physical_contract: str
    segment_id: str
    calculation_segment_id: str
    retrospective: Literal[False]
    quantity_effect: Literal["none"]
    sequence: int | None


class ProductFrameOut(_Out):
    bar_end: datetime
    main_state: MainStateValue
    main_values: dict[str, str | None]
    status: ProductFeatureStatusOut
    action_ids: list[str]
    hint_ids: list[str]


class TrendChannelPointOut(_Out):
    bar_end: datetime
    upper: str | None
    lower: str | None
    formula_version: Literal["newow_hhv_llv_channel_page_v1"]
    status: ProductFeatureStatusOut
    physical_contract: str
    segment_id: str
    source_identity: str
    calculation_segment_id: str


class ChartPriceValueOut(_Out):
    raw: str | None
    display: str | None
    status: ProductFeatureStatusOut


class ChartPriceReferenceOut(_Out):
    surface: Literal["chart_legend"]
    frequency: ProductFrequencyValue
    as_of: datetime
    anchor_bar_end: datetime
    physical_contract: str
    segment_id: str
    calculation_segment_id: str
    input_sha256: str
    formula_version: Literal["newow_chart_legend_hhv_llv10_page_v1"]
    adapter_version: Literal["newow_chart_price_projection_v1"]
    target: ChartPriceValueOut
    absorb: ChartPriceValueOut


class TrendChannelLayerOut(_Out):
    kind: Literal["trend_channel"]
    period: Literal[10]
    formula_version: Literal["newow_hhv_llv_channel_page_v1"]
    points: list[TrendChannelPointOut]


class ChartPriceUnavailableDayOut(_Out):
    trading_day: date
    physical_contract: str
    segment_id: str


class CautionDisplayEventOut(_Out):
    event_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    frequency: ProductFrequencyValue
    bar_end: AwareDatetime
    peak_day: date
    peak_bar_end: AwareDatetime
    first_visible_at: AwareDatetime
    confirmed_at: AwareDatetime | None
    as_of: AwareDatetime
    tentative: bool
    display_state: Literal['tentative', 'confirmed', 'invalidated']
    invalidated_at: AwareDatetime | None
    invalidation_reason: Literal['CONDITION_WITHDRAWN'] | None
    age_bars: int = Field(ge=0)
    home_visible: bool
    detail_visible: bool
    max_tentative_age_bars: Literal[10]
    visibility_basis: Literal['completed_bar']
    display_policy_version: Literal['guiyi_caution_completed_state_v2']
    physical_contract: str
    segment_id: str
    calculation_segment_id: str
    formula_version: Literal['newow_zhaoyao_mirror_repainting_page_v2']
    repainting: Literal[True]
    page_parity: Literal[False]
    executable: Literal[False]

    @model_validator(mode='after')
    def validate_display_identity(self):
        if (not self.event_id or not self.physical_contract or not self.segment_id
                or not self.calculation_segment_id
                or self.bar_end > self.peak_bar_end or self.peak_bar_end > self.as_of
                or self.first_visible_at < self.bar_end or self.first_visible_at > self.as_of
                or self.tentative != (self.display_state == 'tentative')
                or (self.display_state == 'confirmed') != (self.confirmed_at is not None)
                or (self.display_state == 'invalidated') != (self.invalidated_at is not None)
                or (self.display_state == 'invalidated') != (self.invalidation_reason is not None)
                or (self.invalidated_at is not None and not max(self.first_visible_at, self.peak_bar_end) <= self.invalidated_at <= self.as_of)
                or self.home_visible != (self.age_bars <= 1)
                or not self.detail_visible
                or (self.tentative and (self.age_bars > 10 or self.first_visible_at != self.bar_end))
                or (self.confirmed_at is not None and not self.peak_bar_end <= self.confirmed_at <= self.as_of)):
            raise ValueError('NEWOW_CAUTION_DISPLAY_INVALID')
        return self


class DisplayEventOut(_Out):
    event_id: str
    display_version: Literal["newow_public_display_v3431_v1"]
    kind: Literal["OSC_BREAKDOWN", "MAIN_RISE_J", "ZLGJ_J", "TREND_REVERSAL"]
    source_strategy: str
    formula_version: str
    frequency: str
    bar_end: datetime
    known_at: datetime
    physical_contract: str
    segment_id: str
    calculation_segment_id: str
    source_build_id: str | None
    build_bar_end: datetime | None
    build_threshold: str | None
    observed_close: str
    signal_kind: Literal["rebound", "adjust"] | None
    page_parity: Literal[True]
    executable: Literal[False]
    quantity_effect: Literal["none"]


class BreakoutEventOut(_Out):
    event_id: str
    display_version: Literal["newow_breakout_shapes_detail3449_v1"]
    formula_version: Literal["newow_breakout_shapes_detail3449_v1"]
    product: str
    frequency: ProductFrequencyValue
    bar_end: datetime
    known_at: datetime
    occur_bar_end: datetime
    confirmed_at: datetime | None
    physical_contract: str
    segment_id: str
    calculation_segment_id: str
    kind: Literal["true_up", "false_up", "true_down", "false_down", "wick_upper", "wick_lower", "pending"]
    side: Literal["up", "down"]
    level: str
    buffer: str
    threshold: str
    volume_ratio: str | None
    volume_ok: bool
    doubt: bool
    regime: Literal["up", "down", "osc", "unknown"]
    occur_high: str
    occur_low: str
    confirm_close: str | None
    bar_gap: Literal[1] | None
    source_sha256: str
    input_sha256: str
    executable: Literal[False]


class ChartValueOut(_Out):
    reduce_ends: list[AwareDatetime] = Field(default_factory=list)
    breakout_events: list[BreakoutEventOut] = Field(default_factory=list)
    display_events: list[DisplayEventOut] = Field(default_factory=list)
    caution_events: list[CautionDisplayEventOut] = Field(default_factory=list)
    chart_from: date
    chart_through: date
    page_identity: str
    price_unavailable_days: list[ChartPriceUnavailableDayOut]
    bars: list[ProductBarOut]
    frames: list[ProductFrameOut]
    trend_channel: TrendChannelLayerOut | None
    price_reference: ChartPriceReferenceOut | None
    actions: list[ProductActionOut]
    hints: list[ProductHintOut]
    diagnostics: list[str]
    next_before: str | None
    next_older_window: str | None
    repainting: bool
    formal_signal_eligible: bool
    allowed_uses: list[str]


class ReferenceTradeOut(_Out):
    reference_trade_id: str
    product: str
    strategy_code: ProductStrategyValue
    frequency: ProductFrequencyValue
    physical_contract: str
    segment_id: str
    calculation_segment_id: str
    formula_versions: list[str]
    reference_model_version: ReferenceModelVersionValue
    futures_adaptation_version: FuturesAdaptationVersionValue
    input_quality_policy: InputQualityPolicyValue | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    entry_signal_id: str
    entry_sequence: int
    entry_bar_end: datetime
    entry_trading_day: date
    entry_reference_price: str
    exit_signal_id: str | None
    exit_bar_end: datetime | None
    exit_trading_day: date | None
    exit_reference_price: str | None
    status: Literal["OPEN", "CLOSED", "ROLLOVER_INTERRUPTED", "DATA_INTERRUPTED"]
    holding_bars: int
    reference_return_pct: str | None
    mark_bar_end: datetime | None
    mark_reference_price: str | None
    mark_change_pct: str | None
    interrupted_at: datetime | None
    interruption_reason: str | None
    statistics_membership: str | None
    hint_ids: list[str]


class ReferenceSummaryOut(_Out):
    membership_policy: str
    closed_count: int
    win_count: int
    loss_count: int
    flat_count: int
    win_rate_pct: str | None
    mean_return_pct: str | None
    sum_return_percentage_points: str | None
    open_count: int
    interrupted_count: int
    rollover_interrupted_count: int
    data_interrupted_count: int
    initial_count: int


class ReferenceCoverageIntervalOut(_Out):
    since: date
    through: date
    status: Literal["VALID", "WARMING", "PRICE_UNAVAILABLE"]
    physical_contract: str
    segment_id: str
    calculation_segment_id: str | None


class FusionGroupOut(_Out):
    model: Literal["trend", "oscillation", "fusion"]
    reference_model_version: str
    closed_count: int
    sum_return_percentage_points: str | None
    open_count: int
    interrupted_count: int


class FusionTradeOut(_Out):
    reference_trade_id: str
    reference_model_version: str
    physical_contract: str
    segment_id: str
    calculation_segment_id: str
    entry_source: Literal["trend", "oscillation"]
    entry_signal_id: str
    entry_bar_end: datetime
    entry_trading_day: date
    entry_reference_price: str
    exit_source: Literal["trend", "oscillation"] | None
    exit_signal_id: str | None
    exit_bar_end: datetime | None
    exit_trading_day: date | None = Field(default=None, exclude_if=lambda value: value is None)
    exit_reference_price: str | None
    status: Literal["OPEN", "CLOSED", "ROLLOVER_INTERRUPTED", "DATA_INTERRUPTED"]
    holding_bars: int
    reference_return_pct: str | None
    mark_bar_end: datetime | None
    mark_reference_price: str | None
    mark_change_pct: str | None
    interrupted_at: datetime | None
    statistics_membership: Literal["entry_in_window_v1", "initial_before_window"]


class HoldingCurvePointOut(_Out):
    bar_end: datetime
    trading_day: date
    physical_contract: str
    segment_id: str
    calculation_segment_id: str
    reference_trade_id: str | None
    entry_trading_day: date | None
    status: Literal["FLAT", "HOLDING", "INTERRUPTED"]
    closed_return_percentage_points: str
    floating_return_pct: str | None
    marked_return_percentage_points: str | None


class HoldingCurveOut(_Out):
    model_version: Literal["newow_reference_marked_curve_v1"]
    page_parity: Literal[True]
    executable: Literal[False]
    points: list[HoldingCurvePointOut]


class _PageOut(_Out):
    model_config = ConfigDict(extra="forbid", strict=True)


class PagePerformanceSummaryOut(_PageOut):
    cumReturn: str
    accuracy: int
    maxDrawdown: str
    tradeCount: int


class PagePerformanceTradeOut(_PageOut):
    buyDate: str
    buyPrice: str
    sellDate: str
    sellPrice: str
    pct: str
    forceClose: bool
    segment_id: str
    buyBarIsLive: bool | None = Field(default=None, exclude_if=lambda value: value is None)


class PageOpenReferenceOut(_PageOut):
    buyDate: str
    buyPrice: str
    markDate: str
    markPrice: str
    segment_id: str


class PagePerformanceResultOut(_PageOut):
    period: ProductFrequencyValue
    drawdown_kind: Literal["maximum_trade_loss", "peak_difference", "mixed_segment"] | None = Field(default=None, exclude_if=lambda value: value is None)
    summary: PagePerformanceSummaryOut
    dates: list[str]
    equity: list[str]
    trades: list[PagePerformanceTradeOut]
    open_references: list[PageOpenReferenceOut] | None = Field(default=None, exclude_if=lambda value: value is None)
    segment_ids: list[str]
    trading_days: list[str]

    @model_validator(mode="after")
    def aligned_arrays(self):
        if len({len(self.dates), len(self.equity), len(self.segment_ids), len(self.trading_days)}) != 1:
            raise ValueError("page performance arrays are misaligned")
        if self.summary.tradeCount != len(self.trades):
            raise ValueError("page performance trade count is inconsistent")
        return self


class PagePerformanceOut(_PageOut):
    version: Literal[
        "newow_page_performance_v3379_v2", "newow_unified_trueup_page_v1",
        "newow_page_performance_v3475_gap_fill_v1", "newow_unified_trueup_gap_fill_v1",
    ]
    source_version: Literal["3.3.79", "3.4.49", "3.4.75"]
    source_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    page_parity: bool
    kernel_parity: Literal[True]
    return_policy: Literal["source_page", "guiyi_unified_trueup"]
    executable: Literal[False]
    strategy: Literal["trend", "oscillation", "main_rise", "fusion"]
    segment_count: int
    ordinary: PagePerformanceResultOut | None
    ideal: PagePerformanceResultOut | None
    ordinary_interrupted_count: int
    ideal_open_count: int
    input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    source_evidence_sha256: str | None = Field(pattern=r"^[0-9a-f]{64}$")


class FusionComparisonOut(_Out):
    page_performance: PagePerformanceOut
    holding_curve: HoldingCurveOut | None = Field(default=None, exclude_if=lambda value: value is None)
    theoretical: "TheoreticalReferenceOut | None" = Field(default=None, exclude_if=lambda value: value is None)
    fusion_input_sha256: str | None = Field(default=None, exclude_if=lambda value: value is None)
    next_cursor: str | None = Field(default=None, exclude_if=lambda value: value is None)
    record_since: date | None = Field(default=None, exclude_if=lambda value: value is None)
    record_through: date | None = Field(default=None, exclude_if=lambda value: value is None)
    snapshot_schema: Literal["newow_fusion_reference_snapshot_v2"] | None = Field(default=None, exclude_if=lambda value: value is None)
    reference_revision: str | None = Field(default=None, exclude_if=lambda value: value is None)
    summary: FusionGroupOut | None = Field(default=None, exclude_if=lambda value: value is None)
    curve: list[FusionTradeOut] | None = Field(default=None, exclude_if=lambda value: value is None)
    source_profiles: list[str] | None = Field(default=None, exclude_if=lambda value: value is None)
    product: str | None = Field(default=None, exclude_if=lambda value: value is None)
    frequency: ProductFrequencyValue | None = Field(default=None, exclude_if=lambda value: value is None)
    reference_model_version: str
    reference_input_sha256: str
    performance_since: date
    performance_through: date
    reference_cutoff: datetime
    source_formula_versions: list[str]
    page_parity: Literal[True]
    executable: Literal[False]
    groups: list[FusionGroupOut]
    items: list[FusionTradeOut]
    records_truncated: bool


class TheoreticalReturnOut(_Out):
    reference_trade_id: str
    return_pct: str
    ideal_exit_price: str


class TheoreticalReferenceOut(_Out):
    model_version: Literal["newow_hindsight_peak_reference_v1", "newow_dual_fusion_hindsight_peak_high_v1"]
    hindsight: Literal[True]
    executable: Literal[False]
    returns: list[TheoreticalReturnOut]
    sum_return_percentage_points: str
    win_rate_pct: str | None
    mean_return_pct: str | None


class ReferenceUpdateStatusOut(_Out):
    status: Literal["current", "updating"]
    result_through: datetime
    market_through: datetime


class ReferenceValueOut(_Out):
    reference_status: ReferenceUpdateStatusOut | None = Field(default=None, exclude_if=lambda value: value is None)
    page_performance: PagePerformanceOut
    holding_curve: HoldingCurveOut | None = Field(default=None, exclude_if=lambda value: value is None)
    theoretical: TheoreticalReferenceOut | None = Field(default=None, exclude_if=lambda value: value is None)
    performance_since: date
    performance_through: date
    actual_available_through: date
    reference_cutoff: datetime
    reference_input_sha256: str
    history_coverage: Literal["FULL", "PARTIAL"]
    unavailable_days: list[date]
    coverage_intervals: list[ReferenceCoverageIntervalOut]
    fusion_comparison: FusionComparisonOut | None = Field(default=None, exclude_if=lambda value: value is None)
    summary: ReferenceSummaryOut
    items: list[ReferenceTradeOut]
    next_before: str | None
    curve_trades: list[ReferenceTradeOut] | None = Field(default=None, exclude_if=lambda value: value is None)
    storage_mode: Literal["persisted"] | None = Field(
        default=None,
        exclude_if=lambda value: value is None,
    )
    executable: Literal[False]
    auto_order: Literal[False]
    allowed_uses: list[str]


class ReferenceCurveOut(_Out):
    mode: ReferenceModeValue
    points: list[dict[str, Any]] = Field(max_length=2000)
    total_points: int
    sampled: bool
    model_version: str | None = None
    summary: dict[str, Any] | None = None
    drawdown_kind: str | None = None
    period: ProductFrequencyValue | None = None
    annualized_pct: str | None = None
    segment_annuals: list[dict[str, Any]] | None = None
    metrics: dict[str, Any] | None = None
    source_identity: dict[str, Any] | None = None


class ReferenceSplitValueOut(_Out):
    reference_status: ReferenceUpdateStatusOut | None = Field(default=None, exclude_if=lambda value: value is None)
    reference_part: Literal["overview", "curve", "history", "panel"]
    reference_mode: ReferenceModeValue | None = Field(default=None, exclude_if=lambda value: value is None)
    performance_since: date
    performance_through: date
    actual_available_through: date
    reference_cutoff: datetime
    reference_input_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    result_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    record_since: date
    records_window_limited: bool
    history_coverage: Literal["FULL", "PARTIAL"]
    storage_mode: Literal["persisted"] | None = Field(default=None, exclude_if=lambda value: value is None)
    executable: Literal[False]
    auto_order: Literal[False]
    allowed_uses: list[str]
    summary: ReferenceSummaryOut | None = Field(default=None, exclude_if=lambda value: value is None)
    unavailable_days: list[date] | None = Field(default=None, exclude_if=lambda value: value is None)
    coverage_intervals: list[ReferenceCoverageIntervalOut] | None = Field(default=None, exclude_if=lambda value: value is None)
    recent_items: list[dict[str, Any]] | None = Field(default=None, max_length=3, exclude_if=lambda value: value is None)
    page_summaries: dict[str, PagePerformanceSummaryOut | None] | None = Field(default=None, exclude_if=lambda value: value is None)
    fusion_groups: list[FusionGroupOut] | None = Field(default=None, exclude_if=lambda value: value is None)
    curve: ReferenceCurveOut | None = Field(default=None, exclude_if=lambda value: value is None)
    items: list[dict[str, Any]] | None = Field(default=None, max_length=50, exclude_if=lambda value: value is None)
    next_before: str | None = Field(default=None, exclude_if=lambda value: value is None)

    @model_validator(mode="after")
    def single_part(self):
        if self.reference_part in {"overview", "panel"}:
            valid = (self.summary is not None and self.coverage_intervals is not None
                     and self.unavailable_days is not None and self.recent_items is not None
                     and self.page_summaries is not None
                     and (self.curve is None if self.reference_part == "overview" else
                          self.curve is not None and self.curve.mode == self.reference_mode)
                     and self.items is None and self.reference_mode is not None)
        elif self.reference_part == "curve":
            valid = (self.curve is not None and self.curve.mode == self.reference_mode
                     and self.summary is None and self.items is None and self.recent_items is None)
        else:
            valid = (self.items is not None and self.curve is None and self.summary is None
                     and self.reference_mode is not None and self.recent_items is None)
        if not valid:
            raise ValueError("reference parts are mixed")
        return self

    @model_serializer(mode="wrap")
    def serialize_part(self, handler):
        payload = handler(self)
        if self.reference_part == "history":
            payload["next_before"] = self.next_before
        else:
            payload.pop("next_before", None)
        return payload


class SourceFactOut(_Out):
    role: str
    source_category: str
    adapter_version: str
    formula_versions: list[str]
    frequency: ProductFrequencyValue | None
    bar_end: datetime | None
    physical_contract: str | None
    segment_id: str | None
    as_of: datetime
    dependency_sha256: str | None
    status: Literal["ready", "unavailable", "evidence_required"]
    reason_code: str | None


class MainForceControlDataOut(_Out):
    kongpan: list[float]
    status: list[str]
    current_status: str
    formula_version: str


class ZhaoyaoMirrorDataOut(_Out):
    entry: list[float]
    wash: list[float]
    distribution: list[float]
    markup: list[float]
    exit: list[float]
    inducement: list[float]
    peaks: list[int]
    caution: list[int]
    last_bar_fresh_peak: bool = False
    candidate_peak_index: int | None = None
    tentative: list[int] = Field(default_factory=list)
    confirmation_index: list[int] = Field(default_factory=list)
    repainting: Literal[True]
    formal_signal_eligible: Literal[False]
    formula_version: str


class UpDownEnergyDataOut(_Out):
    var4: list[float | None]
    ma10: list[float]
    band_entry: list[int]
    rebound_entry: list[int]
    oversold_entry: list[int]
    var3: list[float]
    ma120: list[float]
    formula_version: str


class TrendReversalDataOut(_Out):
    wr1: list[float]
    wr2: list[float]
    bias: list[float]
    rebound: list[float]
    adjust: list[float]
    ma120: list[float]
    hhv: list[float]
    llv: list[float]
    enough: bool
    bar_count: int
    formula_version: str


class CupPivotValueOut(_Out):
    kind: str
    price: str
    pivot_at: datetime
    confirmed_at: datetime
    pivot_index: int
    confirmed_index: int
    atr_at_pivot: float


class CupWitnessOut(_Out):
    witness_id: str
    candidate_id: str
    left_rim: CupPivotValueOut
    bottom: CupPivotValueOut
    right_rim: CupPivotValueOut
    handle_extreme: CupPivotValueOut
    pivot_price: str
    confirmed_at: datetime
    score: float
    score_breakdown: list[tuple[str, float]]
    volume_facts: list[tuple[str, float]]
    right_leg_median_exact: str
    handle_median_exact: str
    handle_baseline_median_exact: str
    profile_identity: str
    formula_version: str


AuxiliaryDataOut = (
    MainForceControlDataOut
    | ZhaoyaoMirrorDataOut
    | UpDownEnergyDataOut
    | TrendReversalDataOut
    | list[CupWitnessOut]
)


class AuxiliarySegmentOut(_Out):
    physical_contract: str
    segment_id: str
    bar_ends: list[datetime]
    status: ProductFeatureStatusOut
    data: AuxiliaryDataOut | None


class AuxiliaryValueOut(_Out):
    component: Literal[
        "main_force_control", "up_down_energy", "trend_reversal", "zhaoyao_mirror", "cup_handle"
    ]
    formula_version: str
    segments: list[AuxiliarySegmentOut]
    repainting: bool
    formal_signal_eligible: bool
    page_parity: bool
    source_category: str
    allowed_uses: list[str]


class MacdPointOut(_Out):
    bar_end: datetime
    value: FiniteFloat | None
    ready: bool
    valid: bool
    reason: str | None


class MacdDataOut(_Out):
    dif: list[MacdPointOut]
    dea: list[MacdPointOut]
    histogram: list[MacdPointOut]


class MacdSegmentOut(_Out):
    physical_contract: str
    segment_id: str
    bar_ends: list[datetime]
    status: ProductFeatureStatusOut
    data: MacdDataOut


class MacdParametersOut(_Out):
    fast: Literal[12]
    slow: Literal[26]
    signal: Literal[9]


class MacdValueOut(_Out):
    component: Literal["macd"]
    formula_version: Literal["talib_macd_12_26_9_v1"]
    display_adapter_version: Literal["guiyi_newow_macd_display_v2"]
    parameters: MacdParametersOut
    parameters_hash: str = Field(pattern=r"^[0-9a-f]{16}$")
    segments: list[MacdSegmentOut]
    repainting: Literal[False]
    formal_signal_eligible: Literal[False]
    page_parity: Literal[False]
    source_category: Literal["guiyi_product_auxiliary_adapter"]
    allowed_uses: list[Literal["research_display"]]


class ContextSlotOut(_Out):
    frequency: ProductFrequencyValue
    as_of: datetime
    availability: ProductFeatureStatusOut
    confirmation_status: ProductFeatureStatusOut
    identity: ProductIdentityOut | None
    bar_end: datetime | None
    source_identity: str | None
    physical_contract: str | None
    segment_id: str | None
    formula_versions: list[str]
    main_state: MainStateValue | None


class ContextSnapshotOut(_Out):
    as_of: datetime
    weekly: ContextSlotOut
    daily: ContextSlotOut
    hourly: ContextSlotOut
    missing_frequencies: list[ProductFrequencyValue]
    recompute_mode: str
    historical_database_knowledge_reconstructed: Literal[False]


class SourceBarsOut(_Out):
    usage: str
    fact_names: list[str]
    frequency: ProductFrequencyValue
    physical_contract: str | None
    segment_id: str | None
    source_identities: list[str]
    count: int
    first_bar_end: datetime | None
    last_bar_end: datetime | None
    first_trading_day: date | None
    last_trading_day: date | None
    as_of: datetime
    in_sample: bool
    repainting: bool
    repaint_status: ProductFeatureStatusOut
    input_status: ProductFeatureStatusOut


class CompositeInputFactOut(_Out):
    role: str
    value: str
    frequency: ProductFrequencyValue
    bar_end: datetime
    physical_contract: str
    segment_id: str


class CompositeDecisionOut(_Out):
    source_key: str
    selected_key: str
    label: str
    position_range: str
    fallback_used: bool
    warning_branches_unreachable: bool
    position_is_target: bool
    position_is_hand_count: bool
    formula_version: str


class CompositeDirectionOut(_Out):
    token: str
    certainty_points: int
    formula_version: str


class CertaintyBreakdownOut(_Out):
    trend: int
    oscillation: int
    alignment: int
    direction: int
    uncapped_total: int
    total: int
    cap: int | None
    is_probability: Literal[False]
    is_win_rate: Literal[False]
    formula_version: str


class CompositeVolatilityOut(_Out):
    value_pct: str
    level: str
    true_range_count: int
    method: str
    is_wilder_atr: Literal[False]
    formula_version: str


class FirstActionOut(_Out):
    rule_token: str
    level: str
    page_title: str
    page_detail: str
    token_owner: str
    token_is_page_native: Literal[False]
    page_formula_version: str


class WeekDayMatrixOut(_Out):
    key: str
    name: str
    risk: str
    position: str
    formula_version: str


class SubfeatureOut(_Out):
    name: str
    status: ProductFeatureStatusOut
    value: (
        str
        | CompositeDecisionOut
        | CompositeDirectionOut
        | CertaintyBreakdownOut
        | CompositeVolatilityOut
        | FirstActionOut
        | WeekDayMatrixOut
        | None
    )


class CompositeValueOut(_Out):
    decision: CompositeDecisionOut
    direction: CompositeDirectionOut
    certainty: CertaintyBreakdownOut
    volatility: CompositeVolatilityOut | None
    first_action: FirstActionOut
    week_day_matrix: WeekDayMatrixOut
    subfeatures: list[SubfeatureOut]
    input_facts: list[CompositeInputFactOut]
    warning_branches_unreachable: bool
    diagnostic_tokens: None
    ai_copy: None
    six_combo_ranking: None
    evidence_manifest_sha256: str
    page_source_sha256: str
    reachability_sha256: str
    ai_template_evidence_sha256: str
    frozen_results_sha256: str


class CompositeResultOut(_Out):
    status: RuntimeStatusValue
    evidence_status: EvidenceStatusValue
    reason_code: str | None
    as_of: datetime
    formula_versions: list[str]
    source_bars: list[SourceBarsOut]
    value: CompositeValueOut | None


class PageFactOut(_Out):
    value: str | bool
    frequency: ProductFrequencyValue
    bar_end: datetime
    physical_contract: str
    segment_id: str


class TargetDisplayPriceOut(_Out):
    raw_value: str
    display_value: str
    branch: str
    source_frequency: ProductFrequencyValue
    bar_end: datetime
    physical_contract: str
    segment_id: str


class TargetSubfeatureOut(_Out):
    name: str
    status: ProductFeatureStatusOut
    value: str | None


class TargetAbsorbValueOut(_Out):
    target: TargetDisplayPriceOut
    absorb: TargetDisplayPriceOut
    previous_close: None
    display_surface: str
    subfeatures: list[TargetSubfeatureOut]
    evidence_manifest_sha256: str
    inherited_frozen_results_sha256: str


class TargetAbsorbResultOut(_Out):
    status: RuntimeStatusValue
    evidence_status: EvidenceStatusValue
    reason_code: str | None
    as_of: datetime
    display_surface: str | None
    formula_versions: list[str]
    source_bars: list[PageFactOut]
    decision_facts: list[PageFactOut]
    value: TargetAbsorbValueOut | None


class ExplanationValueOut(_Out):
    decision_v2: dict[str, object] | None = Field(default=None, exclude_if=lambda value: value is None)
    context: ContextSnapshotOut
    composite: CompositeResultOut
    target_absorb: TargetAbsorbResultOut
    sources: list[SourceFactOut]
    page_parity: Literal[False]
    allowed_uses: list[str]


class ComparatorTradeOut(_Out):
    entry_bar_end: datetime
    entry_price: str
    exit_bar_end: datetime
    exit_price: str
    return_pct: str
    won: bool
    synthetic_terminal: bool


class ComparatorDisplayOut(_Out):
    cumulative_return_pct: str
    max_drawdown_pct: str
    win_rate_pct: str


class WindowComparisonOut(_Out):
    window: int
    cumulative_return_pct: str
    max_drawdown_pct: str
    trade_count: int
    win_count: int
    loss_count: int
    win_rate_pct: str
    force_closed_at_end: bool
    score: str
    page_display: ComparatorDisplayOut
    trades: list[ComparatorTradeOut]


class ComparatorSourceBarsOut(_Out):
    count: int
    first_trading_day: date | None
    last_trading_day: date | None
    first_bar_end: datetime | None
    last_bar_end: datetime | None
    source_identities: list[str]
    snapshot_kind: str
    fact_identity_fields: list[str]


class ComparatorSegmentOut(_Out):
    physical_contract: str
    segment_id: str
    frequency: ProductFrequencyValue
    authoritative_start_trading_day: date
    authoritative_end_trading_day: date
    source_bars: ComparatorSourceBarsOut
    as_of: datetime
    in_sample: bool
    repainting: bool
    repaint_status: ProductFeatureStatusOut
    input_snapshot_status: ProductFeatureStatusOut
    status: ProductFeatureStatusOut
    results: list[WindowComparisonOut]
    ranked_windows: list[int]


class ComparatorProductValueOut(_Out):
    segments: list[ComparatorSegmentOut]
    default_segment_id: str | None
    candidate_windows: list[int]
    page_formula_version: str
    futures_adapter_version: str
    page_source_kernel_page_parity: Literal[True]
    futures_adapter_page_parity: Literal[False]
    in_sample: Literal[True]
    executable: Literal[False]
    input_mode: str
    subfeatures: list[SubfeatureOut]


class ComparatorResultOut(_Out):
    identity: ProductIdentityOut
    status: RuntimeStatusValue
    evidence_status: EvidenceStatusValue
    reason_code: str | None
    as_of: datetime
    formula_versions: list[str]
    source_bars: list[ComparatorSourceBarsOut]
    value: ComparatorProductValueOut | None


class ComparatorValueOut(_Out):
    result: ComparatorResultOut | None
    executable: Literal[False]
    page_parity: Literal[False]
    synthetic_terminal_is_reference_exit: Literal[False]
    allowed_uses: list[str]


class ChartDeliveryOut(_Out):
    delivery: Literal["delivered", "not_requested"]
    status: ProductFeatureStatusOut | None
    value: ChartValueOut | None


class AuxiliaryDeliveryOut(_Out):
    delivery: Literal["delivered", "not_requested"]
    status: ProductFeatureStatusOut | None
    value: AuxiliaryValueOut | MacdValueOut | None


class ReferenceDeliveryOut(_Out):
    delivery: Literal["delivered", "not_requested"]
    status: ProductFeatureStatusOut | None
    value: ReferenceValueOut | ReferenceSplitValueOut | None


class ExplanationDeliveryOut(_Out):
    delivery: Literal["delivered", "not_requested"]
    status: ProductFeatureStatusOut | None
    value: ExplanationValueOut | None


class ComparatorDeliveryOut(_Out):
    delivery: Literal["delivered", "not_requested"]
    status: ProductFeatureStatusOut | None
    value: ComparatorValueOut | None


class CurrentSnapshotContextOut(_Out):
    frequency: Literal["5m", "15m", "30m", "60m", "1d", "1w"]
    requested_at: datetime
    as_of: datetime
    freshness: Literal["current", "pending_update"]
    expected_trading_day: date | None = None
    available_trading_day: date | None = None
    expected_period_end: datetime | None = None
    available_period_end: datetime | None = None
    current_context: dict[str, str | None] | None = None


class NewowProductResponse(_Out):
    snapshot_context: CurrentSnapshotContextOut | None = None
    meta: ProductMetaOut
    section: Literal["chart", "auxiliary", "reference", "explanation", "comparator"]
    chart: ChartDeliveryOut
    auxiliary: AuxiliaryDeliveryOut
    reference: ReferenceDeliveryOut
    explanation: ExplanationDeliveryOut
    comparator: ComparatorDeliveryOut


class NewowHistoricalSnapshotResponse(_Out):
    schema_version: Literal["newow_historical_snapshot_v1"] = (
        "newow_historical_snapshot_v1"
    )
    product: str
    strategy: ProductStrategyValue
    frequency: ProductFrequencyValue
    series_kind: Literal["actual_dominant"] = "actual_dominant"
    trading_day: date
    as_of: datetime
    validated_sections: list[Literal["chart", "zhaoyao_mirror"]]


class NewowDailySnapshotResponse(_Out):
    schema_version: Literal["newow_daily_snapshot_v1"] = "newow_daily_snapshot_v1"
    product: str
    strategy: ProductStrategyValue
    frequency: Literal["1d"] = "1d"
    series_kind: Literal["actual_dominant"] = "actual_dominant"
    requested_at: datetime
    expected_trading_day: date
    available_trading_day: date
    as_of: datetime
    freshness: Literal["current", "pending_update"]


class NewowWeeklySnapshotResponse(_Out):
    schema_version: Literal["newow_weekly_snapshot_v1"] = "newow_weekly_snapshot_v1"
    product: str
    strategy: ProductStrategyValue
    frequency: Literal["1w"] = "1w"
    series_kind: Literal["actual_dominant"] = "actual_dominant"
    requested_at: datetime
    expected_period_end: datetime
    available_period_end: datetime
    as_of: datetime
    freshness: Literal["current", "pending_update"]
    current_context: dict[str, str | None]


class DeferredFrequencyOut(_Out):
    frequency: ProductFrequencyValue
    reason_code: str


class DeferredSectionOut(_Out):
    section: Literal["chart", "auxiliary", "reference", "explanation", "comparator"]
    reason_code: str


class NewowProductCapabilitiesResponse(_Out):
    schema_version: Literal[
        "newow_product_capabilities_v3",
        "newow_product_capabilities_v4",
        "newow_product_capabilities_v5",
        "newow_product_capabilities_v6",
        "newow_product_capabilities_v7",
        "newow_product_capabilities_v8",
        "newow_product_capabilities_v9",
        "newow_product_capabilities_v10",
        "newow_product_capabilities_v11",
        "newow_product_capabilities_v12",
        "newow_product_capabilities_v13",
        "newow_product_capabilities_v14",
        "newow_product_capabilities_v15",
        "newow_product_capabilities_v16",
        "newow_product_capabilities_v17",
        "newow_product_capabilities_v18",
        "newow_product_capabilities_v19",
        "newow_product_capabilities_v20",
        "newow_product_capabilities_v21",
        "newow_product_capabilities_v22",
        "newow_product_capabilities_v23",
        "newow_product_capabilities_v24",
        "newow_product_capabilities_v25",
        "newow_product_capabilities_v26",
        "newow_product_capabilities_v27",
        "newow_product_capabilities_v28",
        "newow_product_capabilities_v29",
        "newow_product_capabilities_v30",
        "newow_product_capabilities_v31",
        "newow_product_capabilities_v32", "newow_product_capabilities_v33", "newow_product_capabilities_v34", "newow_product_capabilities_v35",
        "newow_product_capabilities_v36",
        "newow_product_capabilities_v37", "newow_product_capabilities_v38",
        "newow_product_capabilities_v39", "newow_product_capabilities_v40",
    ]
    release_stage: Literal[
        "daily",
        "daily_weekly_candidate",
        "au_daily_weekly_hourly_candidate",
        "pd_pt_hourly_candidate",
        "ap_hourly_candidate",
        "daily_weekly",
        "rb_intraday_candidate",
        "black_steel_intraday_candidate",
        "single_product_intraday_candidate",
        "daily_weekly_intraday_history",
        "daily_weekly_hourly_current", "daily_weekly_intraday_current",
    ]
    open_frequencies: list[ProductFrequencyValue]
    weekly_products: list[str] | None = None
    intraday_products: list[str] | None = None
    intraday_as_of: datetime | None = None
    latest_completed_frequencies: list[ProductFrequencyValue] | None = None
    strategy_frequencies: dict[Literal["trend", "oscillation", "main_rise", "dual"], list[ProductFrequencyValue]] | None = None
    deferred_frequencies: list[DeferredFrequencyOut]
    open_sections: list[
        Literal["chart", "auxiliary", "reference", "explanation", "comparator"]
    ]
    deferred_sections: list[DeferredSectionOut]
