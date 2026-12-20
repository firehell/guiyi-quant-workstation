"""An isolated Original JM 15m long-entry research policy over completed inputs."""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.entry import (
    DailyBackground, EntryIntent, EntryObservation, Outcome, evaluate_entry,
)

POLICY = 'original_jm_15m_long_review_v4'
# The independently reviewed signed intersections at the geometry function's
# precision. The interior is a research assumption, without an outer cutoff.
INNER_SUPPORT = (Decimal('-4.484394908644053'), Decimal('12.835507887202757'))
INNER_SUPPORT_EVIDENCE = ('OWNER_20261211_JM2605_FIFTH_BATCH', 'OWNER_20261211_JM2605_ZERO_B')
VolumeScenario = Literal['ACTUAL', 'EQUAL_PREVIOUS', 'NINETY_PERCENT_PREVIOUS']
ConditionalAction = Literal['OPEN_LONG', 'OBSERVE', 'NO_OPEN_LONG']


@dataclass(frozen=True, slots=True)
class NearZeroReview:
    contract: str
    bar_end: datetime
    reviewed_at: datetime
    source_identity: str
    cross_height: Decimal
    classification: Literal['NEAR', 'FAR']
    mode: Literal['CONTEMPORANEOUS', 'POST_HOC']


@dataclass(frozen=True, slots=True)
class JmLongEntryEvidence:
    source_identity: str | None = None
    previous_source_identity: str | None = None
    cross: str | None = None
    cross_height: Decimal | None = None
    cross_distance: Decimal | None = None
    near_zero: str = 'UNCONFIRMED'
    near_zero_basis: str | None = None
    near_zero_review: NearZeroReview | None = None
    inner_support: tuple[Decimal, Decimal] | None = None
    inner_support_evidence: tuple[str, str] | None = None
    volume_scenario: VolumeScenario = 'ACTUAL'
    actual_volume: Decimal | None = None
    evaluated_volume: Decimal | None = None
    previous_volume: Decimal | None = None
    volume_ratio: Decimal | None = None
    volume_relation: str | None = None
    local_close_minus_ema21: Decimal | None = None
    local_ema21_change: Decimal | None = None
    prior_daily_close_minus_ema21: Decimal | None = None
    local_close_minus_prior_daily_ema21: Decimal | None = None
    daily_ema21_changes: tuple[Decimal, ...] = ()
    daily_context: tuple[DailyBackground, ...] = ()
    confirmed_range: bool | None = None


@dataclass(frozen=True, slots=True)
class JmLongEntryDecision:
    status: Outcome
    reasons: tuple[str, ...]
    evidence: JmLongEntryEvidence
    policy: str = POLICY
    intent: EntryIntent | None = None
    conditional_action: ConditionalAction | None = None


def _aware(at: datetime | None) -> bool:
    return isinstance(at, datetime) and at.utcoffset() is not None


def _has_source(value: str | None) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _positive(value: Decimal | None) -> bool:
    return isinstance(value, Decimal) and value.is_finite() and value > 0


def _usable_daily_context(
    observation: EntryObservation, daily_context: tuple[DailyBackground, ...],
) -> tuple[DailyBackground, ...]:
    o = observation
    if not daily_context:
        daily_context = (o.daily,) if o.daily is not None else ()
    if not daily_context or daily_context[-1] != o.daily:
        return ()
    prior = daily_context[-1]
    if type(o.prior_trading_day) is not date or prior.trading_day != o.prior_trading_day:
        return ()
    for daily in daily_context:
        if (daily.contract != o.contract or not _has_source(daily.source_identity) or
                type(daily.trading_day) is not date or daily.trading_day >= o.trading_day or
                not _aware(daily.bar_end) or not _aware(daily.confirmed_at) or
                not daily.bar_end <= daily.confirmed_at < o.confirmed_at or daily.bar_end >= o.bar_end or
                not _positive(daily.close) or not _positive(daily.ema21)):
            return ()
    if any(a.trading_day >= b.trading_day or a.bar_end >= b.bar_end or a.confirmed_at >= b.confirmed_at
           for a, b in zip(daily_context, daily_context[1:])):
        return ()
    return daily_context


def _eligible_review(review: NearZeroReview, observation: EntryObservation, height: Decimal) -> bool:
    at = observation.confirmed_at
    return (
        review.contract == observation.contract and _aware(review.bar_end) and review.bar_end == observation.bar_end
        and _aware(review.reviewed_at) and _has_source(review.source_identity)
        and isinstance(review.cross_height, Decimal) and review.cross_height.is_finite()
        and review.cross_height == height and review.classification in ('NEAR', 'FAR')
        and (review.mode == 'CONTEMPORANEOUS' and observation.bar_end <= review.reviewed_at <= at
             or review.mode == 'POST_HOC' and review.reviewed_at > at)
    )


def _intersection_evidence(
    observation: EntryObservation, evidence: JmLongEntryEvidence, near_zero: NearZeroReview | None,
    use_inner_support_assumption: bool,
) -> tuple[JmLongEntryEvidence, str | None]:
    height = evidence.cross_height
    if near_zero is not None:
        if not _eligible_review(near_zero, observation, height):
            return evidence, 'NEAR_ZERO_REVIEW_IDENTITY_OR_CLOCK_UNPROVEN'
        return replace(evidence, near_zero=near_zero.classification, near_zero_basis=near_zero.mode,
                       near_zero_review=near_zero), None
    if height == 0:
        return replace(evidence, near_zero='NEAR', near_zero_basis='EXACT_ZERO_INTERSECTION'), None
    if use_inner_support_assumption:
        evidence = replace(evidence, inner_support=INNER_SUPPORT, inner_support_evidence=INNER_SUPPORT_EVIDENCE)
        if INNER_SUPPORT[0] <= height <= INNER_SUPPORT[1]:
            return replace(evidence, near_zero='NEAR', near_zero_basis='SIGNED_INNER_SUPPORT_ASSUMPTION'), None
    return evidence, 'NEAR_ZERO_BOUNDARY_UNCONFIRMED'


def _base_evidence(observation, prior_local_ema21, daily_context, volume_scenario, legacy_evidence):
    o = observation
    evidence = JmLongEntryEvidence(volume_scenario=volume_scenario)
    if not legacy_evidence.clock_eligible:
        return evidence
    previous_known = (
        _has_source(o.previous_source_identity) and _aware(o.previous_bar_end) and _aware(o.previous_confirmed_at)
        and o.previous_bar_end < o.bar_end
        and o.previous_bar_end <= o.previous_confirmed_at < o.confirmed_at
    )
    point = None
    if previous_known and all(v is not None for v in (o.previous_dif, o.previous_dea, o.dif, o.dea)):
        point = cross_point((o.previous_dif, o.previous_dea), o.dif, o.dea)
    height = Decimal(str(point.height)) if point is not None and point.cross == 'GOLDEN' else None
    prior_volume = o.previous_volume if previous_known else None
    evaluated_volume = o.volume if volume_scenario == 'ACTUAL' else prior_volume
    if volume_scenario == 'NINETY_PERCENT_PREVIOUS' and prior_volume is not None:
        evaluated_volume = (prior_volume * Decimal('0.9')).to_integral_value(rounding=ROUND_HALF_UP)
    ratio = evaluated_volume / prior_volume if evaluated_volume is not None and _positive(prior_volume) else None
    relation = None
    if ratio is not None:
        relation = 'LOWER' if evaluated_volume < prior_volume else 'HIGHER' if evaluated_volume > prior_volume else 'EQUAL'
    daily = _usable_daily_context(o, daily_context)
    local_gap = o.close - o.ema21 if o.close is not None and o.ema21 is not None else None
    local_change = o.ema21 - prior_local_ema21 if o.ema21 is not None and previous_known and _positive(prior_local_ema21) else None
    return replace(
        evidence, source_identity=o.source_identity, previous_source_identity=o.previous_source_identity if previous_known else None,
        cross=point.cross if point else None, cross_height=height, cross_distance=abs(height) if height is not None else None,
        actual_volume=o.volume, evaluated_volume=evaluated_volume, previous_volume=prior_volume,
        volume_ratio=ratio, volume_relation=relation, local_close_minus_ema21=local_gap, local_ema21_change=local_change,
        prior_daily_close_minus_ema21=daily[-1].close - daily[-1].ema21 if daily else None,
        local_close_minus_prior_daily_ema21=o.close - daily[-1].ema21 if daily and o.close is not None else None,
        daily_ema21_changes=tuple(b.ema21 - a.ema21 for a, b in zip(daily, daily[1:])), daily_context=daily,
        confirmed_range=legacy_evidence.original_confirmed_range,
    )


def _ema_gaps(e: JmLongEntryEvidence) -> tuple[str, ...]:
    basis = (e.local_close_minus_ema21, e.local_ema21_change, e.prior_daily_close_minus_ema21)
    if any(value is None for value in basis) or not e.daily_ema21_changes:
        return ('EMA21_COMPLETED_CONTEXT_UNPROVEN',)
    # This directional context limits the supported opening branch. A mixed
    # context is unresolved: prior cases include both opens and observations.
    if any(value <= 0 for value in (*basis, e.daily_ema21_changes[-1])):
        return ('EMA21_MIXED_CONTEXT_REQUIRES_REVIEW',)
    return ()


def evaluate_jm_15m_long(
    observation: EntryObservation, *, prior_local_ema21: Decimal | None = None,
    daily_context: tuple[DailyBackground, ...] = (), near_zero: NearZeroReview | None = None,
    use_inner_support_assumption: bool = False, volume_scenario: VolumeScenario = 'ACTUAL',
) -> JmLongEntryDecision:
    """Apply an optional near-zero research assumption, then check quantity and price evidence.

    Counterfactual volumes and retrospectively reviewed intersections never create an intent.
    The latest adjacent EMA move is reported alongside earlier supplied moves for review;
    the number of slopes that makes a context meaningful is still an open question.
    """
    o = observation
    if volume_scenario not in ('ACTUAL', 'EQUAL_PREVIOUS', 'NINETY_PERCENT_PREVIOUS') or type(use_inner_support_assumption) is not bool:
        raise ValueError('ORIGINAL_JM_15M_V4_RESEARCH_INPUT_INVALID')
    # Retain v3 validation and the completed range contract, independent of its entry judgment.
    legacy_evidence = evaluate_entry(replace(o, near_zero=None)).evidence
    if (o.product, o.frequency) != ('jm', '15m'):
        return JmLongEntryDecision('WAIT_CONFIRMATION', ('JM_15M_LONG_SCOPE_UNPROVEN',), JmLongEntryEvidence())
    e = _base_evidence(o, prior_local_ema21, daily_context, volume_scenario, legacy_evidence)
    if not legacy_evidence.clock_eligible:
        return JmLongEntryDecision('WAIT_CONFIRMATION', ('COMPLETED_SOURCE_UNPROVEN',), e)
    if e.confirmed_range:
        return JmLongEntryDecision('DO_NOT_OPEN', ('ORIGINAL_CONFIRMED_RANGE_NO_NEW_ENTRY',), e)
    if e.cross in (None, 'UNKNOWN'):
        return JmLongEntryDecision('WAIT_CONFIRMATION', ('ADJACENT_COMPLETED_MACD_UNPROVEN',), e)
    if e.cross != 'GOLDEN':
        return JmLongEntryDecision('DO_NOT_OPEN', ('NO_COMPLETED_GOLDEN_CROSS',), e)
    e, missing_near = _intersection_evidence(o, e, near_zero, use_inner_support_assumption)
    historical_review = e.near_zero_basis == 'POST_HOC'
    if e.near_zero == 'FAR':
        if historical_review:
            return JmLongEntryDecision('WAIT_CONFIRMATION', ('POST_HOC_NEAR_ZERO_REVIEW',), e,
                                       conditional_action='NO_OPEN_LONG')
        return JmLongEntryDecision('DO_NOT_OPEN', ('INTERSECTION_REVIEWED_FAR_FROM_ZERO',), e)
    volume_gap = ('PREVIOUS_VOLUME_COMPARISON_UNPROVEN' if e.volume_relation is None else
                  'LOWER_VOLUME_BOUNDARY_UNCONFIRMED' if e.volume_relation == 'LOWER' else None)
    unresolved = tuple(reason for reason in (missing_near, volume_gap, *_ema_gaps(e)) if reason)
    if unresolved:
        return JmLongEntryDecision('WAIT_CONFIRMATION', unresolved, e)
    research_basis = ('JM_15M_ADJACENT_VOLUME_AND_EMA_SUPPORT_CONTEXT',)
    if e.near_zero_basis == 'SIGNED_INNER_SUPPORT_ASSUMPTION':
        research_basis += ('SIGNED_INNER_SUPPORT_ASSUMPTION',)
    if historical_review or volume_scenario != 'ACTUAL':
        tags = ('POST_HOC_NEAR_ZERO_REVIEW',) if historical_review else ()
        if volume_scenario != 'ACTUAL':
            tags += (f'{volume_scenario}_VOLUME_COUNTERFACTUAL',)
        return JmLongEntryDecision('WAIT_CONFIRMATION', tags + research_basis, e, conditional_action='OPEN_LONG')
    intent = EntryIntent(
        f'{POLICY}:{o.contract}:{o.frequency}:{o.bar_end.astimezone(UTC).isoformat()}:LONG',
        o.product, o.contract, 'LONG', o.confirmed_at, o.frequency, o.bar_end, o.trading_day,
    )
    return JmLongEntryDecision('OPEN', research_basis, e, intent=intent)
