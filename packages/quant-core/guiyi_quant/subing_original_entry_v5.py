"""Original JM 15m long research with separately reviewed EMA21 structure."""
from __future__ import annotations

from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from guiyi_quant.subing_original.entry import DailyBackground, EntryIntent, EntryObservation
from guiyi_quant.subing_original_entry_v4 import (
    ConditionalAction, JmLongEntryDecision, JmLongEntryEvidence, NearZeroReview, VolumeScenario, evaluate_jm_15m_long,
)

POLICY = 'original_jm_15m_long_review_v5'
INNER_SUPPORT = (Decimal('-5.112846035354736'), Decimal('12.835507887202757'))
INNER_SUPPORT_EVIDENCE = ('OWNER_20261212_JM2605_A3', 'OWNER_20261211_JM2605_ZERO_B')
Shape = Literal['STANDING_ABOVE_RISING', 'JUST_RECLAIMED']
Mode = Literal['CONTEMPORANEOUS', 'POST_HOC']


@dataclass(frozen=True, slots=True)
class Ema21ShapeObservation:
    """Two adjacent completed bars verified by the caller on the same physical prefix."""

    contract: str
    bar_end: datetime
    confirmed_at: datetime
    source_identity: str
    previous_bar_end: datetime
    previous_confirmed_at: datetime
    previous_source_identity: str
    current_low: Decimal
    previous_close: Decimal


@dataclass(frozen=True, slots=True)
class Ema21ShapeReview:
    """Technical classification of the local shape, independently of the trade decision."""

    contract: str
    bar_end: datetime
    reviewed_at: datetime
    source_identity: str
    signal_source_identity: str
    previous_source_identity: str
    shape: Shape
    mode: Mode


@dataclass(frozen=True, slots=True)
class JmLongEntryEvidenceV5(JmLongEntryEvidence):
    daily_background: str = 'UNCONFIRMED'
    ema_shape: Shape | None = None
    ema_shape_basis: str | None = None
    ema_shape_review: Ema21ShapeReview | None = None
    ema_shape_observation: Ema21ShapeObservation | None = None
    local_low_minus_ema21: Decimal | None = None
    previous_close_minus_ema21: Decimal | None = None
    lower_volume_observe_assumption: bool = False


@dataclass(frozen=True, slots=True)
class JmLongEntryDecisionV5(JmLongEntryDecision):
    evidence: JmLongEntryEvidenceV5
    policy: str = POLICY


def _aware(at: datetime | None) -> bool:
    return isinstance(at, datetime) and at.utcoffset() is not None


def _positive(value: Decimal | None) -> bool:
    return isinstance(value, Decimal) and value.is_finite() and value > 0


def _background(e: JmLongEntryEvidence) -> str:
    position = e.prior_daily_close_minus_ema21
    if position is None or not e.daily_ema21_changes:
        return 'UNCONFIRMED'
    change = e.daily_ema21_changes[-1]
    if position > 0 and change > 0:
        return 'SUPPORTIVE'
    if position < 0 and change < 0:
        return 'WEAK'
    return 'MIXED'


def _shape_facts(o: EntryObservation, e: JmLongEntryEvidenceV5, facts: Ema21ShapeObservation | None,
                 prior_local_ema21: Decimal | None) -> JmLongEntryEvidenceV5:
    if facts is None or e.previous_source_identity is None or (
        facts.contract, facts.bar_end, facts.confirmed_at, facts.source_identity,
        facts.previous_bar_end, facts.previous_confirmed_at, facts.previous_source_identity,
    ) != (
        o.contract, o.bar_end, o.confirmed_at, e.source_identity,
        o.previous_bar_end, o.previous_confirmed_at, e.previous_source_identity,
    ) or not (_positive(facts.current_low) and _positive(facts.previous_close)
              and _positive(o.close) and _positive(o.ema21) and _positive(prior_local_ema21)):
        return e
    if facts.current_low > o.close:
        return e
    return replace(e, ema_shape_observation=facts, local_low_minus_ema21=facts.current_low - o.ema21,
                   previous_close_minus_ema21=facts.previous_close - prior_local_ema21)


def _resolve_shape(o: EntryObservation, e: JmLongEntryEvidenceV5, review: Ema21ShapeReview | None,
                   use_assumption: bool) -> tuple[JmLongEntryEvidenceV5, str | None]:
    gap, slope = e.local_close_minus_ema21, e.local_ema21_change
    if review is not None:
        valid = (
            (review.contract, review.bar_end, review.signal_source_identity, review.previous_source_identity)
            == (o.contract, o.bar_end, e.source_identity, e.previous_source_identity)
            and e.previous_source_identity is not None and _aware(review.bar_end) and _aware(review.reviewed_at)
            and isinstance(review.source_identity, str) and bool(review.source_identity.strip())
            and (review.mode == 'POST_HOC' and review.reviewed_at > o.confirmed_at
                 or review.mode == 'CONTEMPORANEOUS' and o.bar_end <= review.reviewed_at <= o.confirmed_at)
            and gap is not None and (review.shape == 'JUST_RECLAIMED' and gap >= 0
                                    or review.shape == 'STANDING_ABOVE_RISING' and gap > 0
                                    and slope is not None and slope > 0)
        )
        if not valid:
            return e, 'EMA21_SHAPE_REVIEW_IDENTITY_CLOCK_OR_FACTS_UNPROVEN'
        return replace(e, ema_shape=review.shape, ema_shape_basis=review.mode, ema_shape_review=review), None
    if use_assumption and e.ema_shape_observation is not None and gap is not None and slope is not None:
        # The shape proxy uses relative bar geometry and has no point threshold.
        if e.local_low_minus_ema21 > 0 and e.previous_close_minus_ema21 > 0 and slope > 0:
            return replace(e, ema_shape='STANDING_ABOVE_RISING', ema_shape_basis='COMPLETED_BAR_SHAPE_ASSUMPTION'), None
        if gap >= 0 and e.local_low_minus_ema21 <= 0 and e.previous_close_minus_ema21 <= 0:
            return replace(e, ema_shape='JUST_RECLAIMED', ema_shape_basis='COMPLETED_BAR_SHAPE_ASSUMPTION'), None
    return e, None


def _conditional(e: JmLongEntryEvidenceV5, action: ConditionalAction, reasons: tuple[str, ...]) -> JmLongEntryDecisionV5:
    tags = ()
    if e.near_zero_basis == 'POST_HOC':
        tags += ('POST_HOC_NEAR_ZERO_REVIEW',)
    if e.ema_shape_basis == 'POST_HOC':
        tags += ('POST_HOC_EMA21_SHAPE_REVIEW',)
    if e.volume_scenario != 'ACTUAL':
        tags += (f'{e.volume_scenario}_VOLUME_COUNTERFACTUAL',)
    return JmLongEntryDecisionV5('WAIT_CONFIRMATION', tags + reasons, e, conditional_action=action)


def evaluate_jm_15m_long_v5(
    observation: EntryObservation, *, prior_local_ema21: Decimal | None = None,
    daily_context: tuple[DailyBackground, ...] = (), near_zero: NearZeroReview | None = None,
    ema_shape: Ema21ShapeReview | None = None, ema_shape_observation: Ema21ShapeObservation | None = None,
    use_inner_support_assumption: bool = False, use_ema_shape_assumption: bool = False,
    use_lower_volume_observe_assumption: bool = False, volume_scenario: VolumeScenario = 'ACTUAL',
) -> JmLongEntryDecisionV5:
    """Evaluate the chart contracts before the research intent. Prices and slopes stay separate from shape judgments."""
    if any(type(value) is not bool for value in (
        use_inner_support_assumption, use_ema_shape_assumption, use_lower_volume_observe_assumption,
    )):
        raise ValueError('ORIGINAL_JM_15M_V5_RESEARCH_INPUT_INVALID')
    o = observation
    base = evaluate_jm_15m_long(o, prior_local_ema21=prior_local_ema21, daily_context=daily_context,
                               near_zero=near_zero, volume_scenario=volume_scenario)
    e = JmLongEntryEvidenceV5(**{f.name: getattr(base.evidence, f.name) for f in fields(JmLongEntryEvidence)},
                             daily_background=_background(base.evidence),
                             lower_volume_observe_assumption=use_lower_volume_observe_assumption)
    e = _shape_facts(o, e, ema_shape_observation, prior_local_ema21)
    if e.source_identity is None or e.confirmed_range or e.cross != 'GOLDEN' or e.near_zero == 'FAR':
        return JmLongEntryDecisionV5(base.status, base.reasons, e, conditional_action=base.conditional_action)
    if near_zero is None and use_inner_support_assumption:
        e = replace(e, inner_support=INNER_SUPPORT, inner_support_evidence=INNER_SUPPORT_EVIDENCE)
        if e.near_zero == 'UNCONFIRMED' and INNER_SUPPORT[0] <= e.cross_height <= INNER_SUPPORT[1]:
            e = replace(e, near_zero='NEAR', near_zero_basis='SIGNED_INNER_SUPPORT_ASSUMPTION')
    e, shape_gap = _resolve_shape(o, e, ema_shape, use_ema_shape_assumption)
    missing_near = 'NEAR_ZERO_REVIEW_IDENTITY_OR_CLOCK_UNPROVEN' if near_zero is not None else 'NEAR_ZERO_BOUNDARY_UNCONFIRMED'
    needs = tuple(reason for reason in (missing_near if e.near_zero != 'NEAR' else None, shape_gap,
                  'PREVIOUS_VOLUME_COMPARISON_UNPROVEN' if e.volume_relation is None else None) if reason)
    if needs:
        return JmLongEntryDecisionV5('WAIT_CONFIRMATION', needs, e)
    basis = ()
    if e.near_zero_basis == 'SIGNED_INNER_SUPPORT_ASSUMPTION':
        basis += ('SIGNED_INNER_SUPPORT_ASSUMPTION',)
    if e.ema_shape_basis == 'COMPLETED_BAR_SHAPE_ASSUMPTION':
        basis += ('COMPLETED_BAR_EMA21_SHAPE_ASSUMPTION',)
    if e.daily_background == 'WEAK' and e.ema_shape == 'JUST_RECLAIMED':
        return _conditional(e, 'OBSERVE', basis + ('WEAK_DAILY_WITH_JUST_RECLAIMED_15M_EMA21',))
    if e.volume_relation == 'LOWER':
        reasons = basis + ('LOWER_VOLUME_BOUNDARY_UNCONFIRMED',)
        if use_lower_volume_observe_assumption:
            return _conditional(e, 'OBSERVE', reasons + ('LOWER_VOLUME_OBSERVE_ASSUMPTION',))
        return JmLongEntryDecisionV5('WAIT_CONFIRMATION', reasons, e)
    if e.daily_background == 'WEAK' and e.ema_shape == 'STANDING_ABOVE_RISING':
        basis += ('WEAK_DAILY_WITH_ESTABLISHED_15M_EMA21_RECOVERY',)
    elif (e.daily_background == 'SUPPORTIVE' and e.local_close_minus_ema21 is not None
          and e.local_close_minus_ema21 > 0 and e.local_ema21_change is not None and e.local_ema21_change > 0):
        basis += ('JM_15M_ADJACENT_VOLUME_AND_EMA_SUPPORT_CONTEXT',)
    else:
        reason = 'EMA21_COMPLETED_CONTEXT_UNPROVEN' if e.daily_background == 'UNCONFIRMED' else 'EMA21_MIXED_CONTEXT_REQUIRES_REVIEW'
        return JmLongEntryDecisionV5('WAIT_CONFIRMATION', basis + (reason,), e)
    if e.near_zero_basis == 'POST_HOC' or e.ema_shape_basis == 'POST_HOC' or volume_scenario != 'ACTUAL':
        return _conditional(e, 'OPEN_LONG', basis)
    intent = EntryIntent(f'{POLICY}:{o.contract}:15m:{o.bar_end.astimezone(UTC).isoformat()}:LONG',
                         o.product, o.contract, 'LONG', o.confirmed_at, o.frequency, o.bar_end, o.trading_day)
    return JmLongEntryDecisionV5('OPEN', basis, e, intent=intent)
