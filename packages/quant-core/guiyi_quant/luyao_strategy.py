"""Luyao course research. Completed-bar observations have no order or fill semantics."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from collections.abc import Iterable
from typing import Literal

from .compute import BarSeries, PatternEngine, SeriesIdentity
from .compute.contracts import require_aware
from .compute.patterns import FORMULA_VERSION as PATTERN_VERSION, PatternEvent, PatternState

STRATEGY_ID = "luyao_price_action"
FORMULA_VERSION = "luyao_confirmed_structure_v1"
PROFILE_ID = "luyao_30m_course_right_side_v1"
LECTURE_PROFILE_ID = "luyao_lecture_annotated_v1"
RISK_VERSION = "luyao_commodity_200k_12pct_v1"
MARGIN_BUDGET = Decimal("200000")
CASH_RISK = MARGIN_BUDGET * Decimal("0.12")
MIN_OPEN_INTEREST = 100_000
# 2.0 pp. 13, 15–18. The rectangle is only a proxy for consolidation.
SUPPORTED_KINDS = frozenset({
    "double_top", "double_bottom", "head_shoulders", "inverse_head_shoulders",
    "rectangle", "symmetric_triangle", "rising_trendline", "falling_trendline",
})
Side = Literal["LONG", "SHORT"]


PIVOT_SPACE_CANDIDATE = "luyao_confirmed_opposing_pivot_2r_v1"


def opposing_pivot_space(side: Side, reference: Decimal, required: Decimal | None,
                         confirmed_prices: Iterable[Decimal]) -> tuple[Decimal | None, bool | None]:
    """Research veto only. Supply confirmed highs for a long idea and confirmed lows for a short."""
    if side not in ("LONG", "SHORT") or not reference.is_finite() or reference <= 0:
        raise ValueError("INVALID_PIVOT_SPACE_CONTEXT")
    if required is not None and (not required.is_finite() or required <= 0):
        raise ValueError("INVALID_REQUIRED_SPACE")
    direction = 1 if side == "LONG" else -1
    distances = []
    for price in confirmed_prices:
        if not price.is_finite() or price <= 0:
            raise ValueError("INVALID_PIVOT_PRICE")
        if (distance := direction * (price - reference)) > 0:
            distances.append(distance)
    if not distances:
        return None, None
    nearest = min(distances)
    return reference + direction * nearest, None if required is None else nearest < required


@dataclass(frozen=True, slots=True)
class Setup:
    source: SeriesIdentity
    pattern_id: str
    kind: str
    trigger: str
    side: Side
    bar_end: datetime
    available_at: datetime
    reference_price: Decimal  # Signal Bar close, never a fill.
    boundary_price: Decimal
    confirmed_at: datetime
    input_prefix_digest: str
    pattern_parameters_hash: str
    formula_version: str = FORMULA_VERSION
    pattern_version: str = PATTERN_VERSION
    profile_id: str = PROFILE_ID


def anchor_side(event: PatternEvent) -> Side | None:
    """Only tradeable Luyao boundary observations, shared by replay and live-prefix research."""
    if event.geometry.kind not in SUPPORTED_KINDS or event.boundary is None:
        return None
    touch = event.state == PatternState.CONFIRMED and event.reason == "TOUCH"
    if not touch and event.state not in (PatternState.BREAKOUT, PatternState.RETEST):
        return None
    # A breached trend line loses its old role. Wait for a retest of the new role.
    if event.geometry.kind.endswith("trendline") and event.state == PatternState.BREAKOUT:
        return None
    # Resistance rejects long moves on touch. A break above it has the opposite side.
    return "LONG" if (event.boundary.side == "up") != touch else "SHORT"


def replay(series: BarSeries, *, as_of: datetime) -> tuple[Setup, ...]:
    """Emit distinct boundary events from the shared engine on one qualified physical prefix."""
    if series.identity.frequency != "30m":
        raise ValueError("LUYAO_REQUIRES_30M")
    engine = PatternEngine(series.identity)
    setups = []
    for bar in series.bars[:series.available_count(as_of)]:
        frame = engine.advance(bar)
        if frame.point.status in ("INVALID", "UNKNOWN", "ERROR"):
            raise ValueError(frame.point.diagnostic or "UNQUALIFIED_PREFIX")
        for event in frame.events:
            side = anchor_side(event)
            if side is None:
                continue
            touch = event.reason == "TOUCH"
            setups.append(Setup(
                event.source, event.pattern_id, event.geometry.kind, "TOUCH" if touch else event.state.value,
                side, event.bar_end, event.available_at, Decimal(str(bar.close)),
                Decimal(str(event.boundary.price_at(event.bar_index))), event.confirmed_at,
                engine.prefix_digest, event.parameters_hash,
            ))
    return tuple(setups)


def legacy_pdf_location(*, six_month_high: Decimal, six_month_low: Decimal,
                        current: Decimal, trend: Literal["UP", "DOWN", "RANGE"]) -> str:
    """2023 PDF p.2 only. Caller supplies verified half-year extrema and the assessed trend."""
    if any(not isinstance(p, Decimal) or not p.is_finite() or p <= 0
           for p in (six_month_high, six_month_low, current)):
        raise ValueError("INVALID_HALF_YEAR_PRICES")
    if not six_month_low <= current <= six_month_high or trend not in ("UP", "DOWN", "RANGE"):
        raise ValueError("INVALID_HALF_YEAR_CONTEXT")
    span = six_month_high - six_month_low
    if trend == "UP" and span > six_month_low * Decimal("0.2") and 3*(six_month_high-current) < span:
        return "HIGH_SHORT_ONLY"
    if trend == "DOWN" and span > six_month_high * Decimal("0.2") and 3*(current-six_month_low) < span:
        return "LOW_LONG_ONLY"
    return "MIDDLE_USE_STRUCTURE"


@dataclass(frozen=True, slots=True)
class LectureReading:
    """Contemporaneous chart/flow annotations. A stable evidence reference is required."""

    source: SeriesIdentity
    evidence_id: str
    side: Side
    observed_at: datetime
    available_at: datetime
    route: Literal["ANCHOR", "ABSOLUTE_REVERSAL"]
    location: Literal["ABSOLUTE_LOW", "ABSOLUTE_HIGH", "RELATIVE", "MIDDLE"]
    new_adverse_extreme: bool | None
    anchor_type: Literal["PRIOR_EXTREME", "NECKLINE", "CHANNEL", "DENSITY_EDGE"] | None = None
    anchor_price: Decimal | None = None
    anchor_intact_and_near: bool | None = None
    consolidation_bars: int | None = None
    favorable_intraday_impulse: bool | None = None
    intraday_price_reversed: bool | None = None
    volume_expanded: bool | None = None
    open_interest_changed: bool | None = None
    market_sentiment_supports: bool | None = None


def check_lecture_reading(reading: LectureReading, *, decision_at: datetime) -> None:
    """A bounded, annotated subset of the two lecture routes; unknown observations cannot pass."""
    for at in (reading.observed_at, reading.available_at, decision_at):
        require_aware(at)
    if not reading.observed_at <= reading.available_at < decision_at or not reading.evidence_id.strip():
        raise ValueError("LECTURE_EVIDENCE_NOT_AVAILABLE")
    if reading.side not in ("LONG", "SHORT") or reading.location not in (
        "ABSOLUTE_LOW", "ABSOLUTE_HIGH", "RELATIVE", "MIDDLE",
    ):
        raise ValueError("DIRECTION_OR_LOCATION_UNKNOWN")
    contrary_zone = "ABSOLUTE_HIGH" if reading.side == "LONG" else "ABSOLUTE_LOW"
    if reading.location == contrary_zone:
        raise ValueError("DIRECTION_OPPOSES_ABSOLUTE_ZONE")
    if reading.new_adverse_extreme is not False:
        raise ValueError("EXTREME_NOT_REJECTED")
    if reading.route == "ABSOLUTE_REVERSAL":
        required_location = "ABSOLUTE_LOW" if reading.side == "LONG" else "ABSOLUTE_HIGH"
        confirmations = (reading.intraday_price_reversed, reading.volume_expanded,
                         reading.open_interest_changed)
        if reading.location != required_location or not all(value is True for value in confirmations):
            raise ValueError("REVERSAL_CONFIRMATION_REQUIRED")
        return
    if reading.route != "ANCHOR":
        raise ValueError("UNKNOWN_LECTURE_ROUTE")
    if (reading.anchor_type not in ("PRIOR_EXTREME", "NECKLINE", "CHANNEL", "DENSITY_EDGE")
            or reading.anchor_intact_and_near is not True
            or not isinstance(reading.anchor_price, Decimal)
            or not reading.anchor_price.is_finite() or reading.anchor_price <= 0):
        raise ValueError("VALID_NEARBY_ANCHOR_REQUIRED")
    consolidated = type(reading.consolidation_bars) is int and 1 <= reading.consolidation_bars
    if not consolidated and reading.favorable_intraday_impulse is not True:
        raise ValueError("ANCHOR_CONFIRMATION_REQUIRED")


@dataclass(frozen=True, slots=True)
class EntryReview:
    """Point-in-time evidence for ONE observed setup and one proposed reference entry."""

    setup: Setup | LectureReading
    available_at: datetime
    evidence_id: str
    entry: Decimal
    tick_size: Decimal
    multiplier: Decimal
    margin_per_lot: Decimal  # For this physical contract, direction and entry price.
    open_interest: int
    is_rank_one_commodity: bool
    outside_delivery_and_prior_month: bool
    correlated_positions_after_entry: int
    product_is_flat: bool  # Across all delivery months. No pyramiding.
    direction_allowed: bool  # Reviewed daily context, no chasing an intraday spike.
    invalidation: Decimal | None  # Structural failure level on the adverse side.
    first_obstacle: Decimal  # Nearest reviewed opposing level, required as evidence.


@dataclass(frozen=True, slots=True)
class RiskLevels:
    """Research quantities and price thresholds. No execution assumptions."""

    side: Side
    entry: Decimal
    lots: int
    initial_stop: Decimal
    breakeven_trigger: Decimal
    profit_review_trigger: Decimal
    setup: Setup | LectureReading
    evidence_id: str
    decision_at: datetime
    risk_version: str = RISK_VERSION


def qualify(review: EntryReview, *, decision_at: datetime) -> RiskLevels:
    """Fail closed. The proposed price and structural assessment must be known before review."""
    require_aware(review.available_at)
    require_aware(decision_at)
    require_aware(review.setup.available_at)
    if not review.setup.available_at <= review.available_at < decision_at or not review.evidence_id.strip():
        raise ValueError("ENTRY_EVIDENCE_NOT_AVAILABLE")
    if isinstance(review.setup, LectureReading):
        check_lecture_reading(review.setup, decision_at=decision_at)
    elif not isinstance(review.setup, Setup) or (
        review.setup.source.frequency != "30m" or review.setup.kind not in SUPPORTED_KINDS
        or (review.setup.profile_id, review.setup.formula_version, review.setup.pattern_version)
        != (PROFILE_ID, FORMULA_VERSION, PATTERN_VERSION)
    ):
        raise ValueError("SETUP_PROFILE_MISMATCH")
    if (review.is_rank_one_commodity is not True or review.outside_delivery_and_prior_month is not True
            or review.product_is_flat is not True or review.direction_allowed is not True):
        raise ValueError("ENTRY_CONTEXT_EXCLUDED")
    if (type(review.open_interest) is not int or review.open_interest < MIN_OPEN_INTEREST
            or type(review.correlated_positions_after_entry) is not int
            or not 1 <= review.correlated_positions_after_entry <= 2):
        raise ValueError("LIQUIDITY_OR_GROUP_LIMIT")
    prices = (review.entry, review.tick_size, review.multiplier, review.margin_per_lot,
              review.first_obstacle)
    if any(not isinstance(x, Decimal) or not x.is_finite() or x <= 0 for x in prices):
        raise ValueError("INVALID_CONTRACT_OR_LEVEL")
    if review.entry % review.tick_size:
        raise ValueError("ENTRY_OFF_TICK")
    if review.setup.side not in ("LONG", "SHORT"):
        raise ValueError("INVALID_DIRECTION")
    lots = int(MARGIN_BUDGET // review.margin_per_lot)
    if not lots:
        raise ValueError("MARGIN_BUDGET_INSUFFICIENT")
    tick_value = lots * review.multiplier * review.tick_size
    risk_ticks = CASH_RISK / tick_value
    stop_distance = risk_ticks.to_integral_value(rounding=ROUND_FLOOR) * review.tick_size
    protect_distance = risk_ticks.to_integral_value(rounding=ROUND_CEILING) * review.tick_size
    review_distance = (2 * risk_ticks).to_integral_value(rounding=ROUND_CEILING) * review.tick_size
    direction = 1 if review.setup.side == "LONG" else -1
    room = direction * (review.first_obstacle - review.entry)
    if stop_distance <= 0:
        raise ValueError("CASH_RISK_BELOW_ONE_TICK")
    without_anchor = isinstance(review.setup, LectureReading) and review.setup.route == "ABSOLUTE_REVERSAL"
    if review.invalidation is not None or not without_anchor:
        invalidation = review.invalidation
        if (not isinstance(invalidation, Decimal) or not invalidation.is_finite() or invalidation <= 0
                or not 0 < direction * (review.entry - invalidation) <= stop_distance):
            raise ValueError("STRUCTURAL_STOP_OUTSIDE_BUDGET")
    if room < review_distance:
        raise ValueError("INSUFFICIENT_REWARD_SPACE")
    stop = review.entry - direction * stop_distance
    protect = review.entry + direction * protect_distance
    profit = review.entry + direction * review_distance
    if min(stop, protect, profit) <= 0:
        raise ValueError("UNREACHABLE_PRICE_LEVEL")
    return RiskLevels(review.setup.side, review.entry, lots, stop, protect, profit,
                      review.setup, review.evidence_id, decision_at)


@dataclass(frozen=True, slots=True)
class ManagementObservation:
    levels: RiskLevels
    at: datetime
    price: Decimal
    active_stop: Decimal
    status: str
    protected: bool
    profit_review_started: bool


def observe_price(levels: RiskLevels, *, price: Decimal, observed_at: datetime,
                  previous: ManagementObservation | None = None) -> ManagementObservation:
    """Classify an ordered price observation, without inferring any intra-Bar path or fill."""
    require_aware(observed_at)
    if not isinstance(price, Decimal) or not price.is_finite() or price <= 0:
        raise ValueError("INVALID_OBSERVED_PRICE")
    if observed_at <= levels.decision_at or (previous and (
        levels != previous.levels or observed_at <= previous.at or previous.status == "STOP_CROSSED"
    )):
        raise ValueError("OBSERVATION_OUT_OF_SEQUENCE")
    direction = 1 if levels.side == "LONG" else -1
    protected = previous.protected if previous else False
    profit_review_started = previous.profit_review_started if previous else False
    stop = levels.entry if protected else levels.initial_stop
    if direction * (price - stop) <= 0:
        status = "STOP_CROSSED"
    else:
        protected = protected or direction * (price - levels.breakeven_trigger) >= 0
        stop = levels.entry if protected else levels.initial_stop
        profit_review_started = profit_review_started or direction * (price - levels.profit_review_trigger) >= 0
        if profit_review_started:
            status = "PROFIT_REVIEW"
        else:
            status = "BREAKEVEN_PROTECTED" if protected else "HOLD"
    return ManagementObservation(levels, observed_at, price, stop, status, protected, profit_review_started)
