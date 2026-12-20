"""Reviewed JM 15m long entry with scoped volume and EMA21 recovery evidence."""
from __future__ import annotations

from dataclasses import dataclass, fields, replace
from datetime import UTC, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from guiyi_quant.subing_original.entry import DailyBackground, EntryIntent, EntryObservation
from guiyi_quant.subing_original_entry_v4 import NearZeroReview, VolumeScenario
from guiyi_quant.subing_original_entry_v5 import (
    Ema21ShapeObservation, Ema21ShapeReview, JmLongEntryDecisionV5, JmLongEntryEvidenceV5, Mode,
    evaluate_jm_15m_long_v5,
)

POLICY = 'original_jm_15m_long_review_v6'
# The signed interval is an optional interpolation of reviewed positive examples.
INNER_SUPPORT = (Decimal('-7.902240444185077'), Decimal('12.835507887202757'))
INNER_SUPPORT_EVIDENCE = ('OWNER_20261212_JM2605_A7_NEGATIVE_NEAR', 'OWNER_20261211_JM2605_ZERO_B')
VolumeScenarioV6 = VolumeScenario | Literal['NINETY_FIVE_PERCENT_PREVIOUS', 'NINETY_NINE_PERCENT_PREVIOUS']
VOLUME_FRACTIONS = {'NINETY_FIVE_PERCENT_PREVIOUS': Decimal('.95'), 'NINETY_NINE_PERCENT_PREVIOUS': Decimal('.99')}


@dataclass(frozen=True, slots=True)
class ReviewedVolumeContext:
    """A technical volume assessment limited to one certified scenario and input pair."""

    contract: str
    bar_end: datetime
    reviewed_at: datetime
    source_identity: str
    signal_source_identity: str
    previous_source_identity: str
    actual_volume: Decimal
    previous_volume: Decimal
    evaluated_volume: Decimal
    scenario: VolumeScenarioV6
    assessment: Literal['ACCEPTABLE', 'INSUFFICIENT']
    mode: Mode


@dataclass(frozen=True, slots=True)
class ReviewedIntrabarRecovery:
    """An independently reviewed intrabar dip and recovery that has not stood firm."""

    contract: str
    bar_end: datetime
    reviewed_at: datetime
    source_identity: str
    signal_source_identity: str
    previous_source_identity: str
    mode: Mode


@dataclass(frozen=True, slots=True)
class JmLongEntryEvidenceV6(JmLongEntryEvidenceV5):
    volume_scenario: VolumeScenarioV6 = 'ACTUAL'
    reviewed_volume: ReviewedVolumeContext | None = None
    volume_ladder_basis: str | None = None
    intrabar_recovery_basis: str | None = None
    intrabar_recovery_review: ReviewedIntrabarRecovery | None = None


@dataclass(frozen=True, slots=True)
class JmLongEntryDecisionV6(JmLongEntryDecisionV5):
    evidence: JmLongEntryEvidenceV6
    policy: str = POLICY


def _review_is_bound(review, o, e):
    at = review.reviewed_at
    return (
        isinstance(at, datetime) and at.utcoffset() is not None
        and (review.contract, review.bar_end, review.signal_source_identity, review.previous_source_identity)
        == (o.contract, o.bar_end, e.source_identity, e.previous_source_identity)
        and e.source_identity is not None and e.previous_source_identity is not None
        and isinstance(review.source_identity, str) and bool(review.source_identity.strip())
        and (review.mode == 'POST_HOC' and at > o.confirmed_at
             or review.mode == 'CONTEMPORANEOUS' and o.bar_end <= at <= o.confirmed_at)
    )


def _evaluate_volume(o, scenario):
    if scenario in VOLUME_FRACTIONS:
        if o.previous_volume is None:
            return replace(o, volume=None), 'ACTUAL'
        quantity = _rounded_volume(o.previous_volume, VOLUME_FRACTIONS[scenario])
        return replace(o, volume=quantity), 'ACTUAL'
    return o, scenario


def _rounded_volume(previous_volume, fraction):
    return (previous_volume * fraction).to_integral_value(rounding=ROUND_HALF_UP)


def _ladder_point(e):
    if e.volume_relation != 'LOWER' or e.daily_background != 'SUPPORTIVE':
        return None
    lower = _rounded_volume(e.previous_volume, Decimal('.95'))
    upper = _rounded_volume(e.previous_volume, Decimal('.99'))
    if 0 < lower < upper < e.previous_volume:
        if e.evaluated_volume == upper:
            return 'OWNER_A9_99_PERCENT_VOLUME_POINT_ASSUMPTION', 'OPEN_LONG'
        if e.evaluated_volume == lower:
            return 'OWNER_A9_95_PERCENT_VOLUME_POINT_ASSUMPTION', 'OBSERVE'
    return None


def _recovery_geometry(e):
    return (e.ema_shape_observation is not None and e.local_close_minus_ema21 > 0
            and e.previous_close_minus_ema21 > 0 and e.local_low_minus_ema21 < 0
            and e.local_ema21_change is not None and e.local_ema21_change > 0)


def _post_hoc_reasons(evidence):
    return tuple(reason for mode, reason in (
        (evidence.near_zero_basis, 'POST_HOC_NEAR_ZERO_REVIEW'),
        (evidence.ema_shape_basis, 'POST_HOC_EMA21_SHAPE_REVIEW'),
        (evidence.intrabar_recovery_basis, 'POST_HOC_EMA21_RECOVERY_REVIEW'),
        (evidence.reviewed_volume.mode if evidence.reviewed_volume else None, 'POST_HOC_SCOPED_VOLUME_REVIEW'),
    ) if mode == 'POST_HOC')


def _conditional(action, reasons, evidence):
    all_reasons = tuple(dict.fromkeys(_post_hoc_reasons(evidence) + reasons))
    return JmLongEntryDecisionV6('WAIT_CONFIRMATION', all_reasons, evidence,
                                 conditional_action=action)


def _open_or_conditional(observation, reasons, evidence):
    if evidence.volume_scenario != 'ACTUAL' or _post_hoc_reasons(evidence):
        return _conditional('OPEN_LONG', reasons, evidence)
    o = observation
    intent = EntryIntent(f'{POLICY}:{o.contract}:15m:{o.bar_end.astimezone(UTC).isoformat()}:LONG',
                         o.product, o.contract, 'LONG', o.confirmed_at, o.frequency, o.bar_end, o.trading_day)
    return JmLongEntryDecisionV6('OPEN', reasons, evidence, intent=intent)


def evaluate_jm_15m_long_v6(
    observation: EntryObservation, *, prior_local_ema21: Decimal | None = None,
    daily_context: tuple[DailyBackground, ...] = (), near_zero: NearZeroReview | None = None,
    ema_shape: Ema21ShapeReview | None = None, ema_shape_observation: Ema21ShapeObservation | None = None,
    use_inner_support_assumption: bool = False, use_ema_shape_assumption: bool = False,
    use_lower_volume_observe_assumption: bool = False, volume_scenario: VolumeScenarioV6 = 'ACTUAL',
    use_a9_volume_ladder_assumption: bool = False,
    volume_review: ReviewedVolumeContext | None = None, recovery_review: ReviewedIntrabarRecovery | None = None,
) -> JmLongEntryDecisionV6:
    """Apply existing causal facts, with optional research inference or scoped technical reviews."""
    for flag in (use_inner_support_assumption, use_ema_shape_assumption, use_lower_volume_observe_assumption,
                 use_a9_volume_ladder_assumption):
        if type(flag) is not bool:
            raise ValueError('ORIGINAL_JM_15M_V6_RESEARCH_INPUT_INVALID')
    o = observation
    options = dict(prior_local_ema21=prior_local_ema21, daily_context=daily_context, near_zero=near_zero,
                   ema_shape=ema_shape, ema_shape_observation=ema_shape_observation,
                   use_ema_shape_assumption=use_ema_shape_assumption,
                   use_lower_volume_observe_assumption=use_lower_volume_observe_assumption)
    # Establish valid completed facts before deriving a hypothetical quantity or signed near-zero proxy.
    market = evaluate_jm_15m_long_v5(o, **options)
    e = JmLongEntryEvidenceV6(**{f.name: getattr(market.evidence, f.name) for f in fields(JmLongEntryEvidenceV5)})
    if volume_scenario not in ('ACTUAL', 'EQUAL_PREVIOUS', 'NINETY_PERCENT_PREVIOUS', *VOLUME_FRACTIONS):
        raise ValueError('ORIGINAL_JM_15M_V6_VOLUME_SCENARIO_INVALID')
    if e.source_identity is None or e.confirmed_range or e.cross != 'GOLDEN' or e.near_zero == 'FAR':
        if volume_scenario != 'ACTUAL':
            # The hypothetical comparison was never evaluated. Actual and adjacent market volumes still have their own fields.
            e = replace(e, volume_scenario=volume_scenario, evaluated_volume=None, volume_ratio=None, volume_relation=None)
        return JmLongEntryDecisionV6(market.status, market.reasons, e, conditional_action=market.conditional_action)

    signed_assumption = False
    if near_zero is None and use_inner_support_assumption and e.near_zero == 'UNCONFIRMED':
        signed_assumption = INNER_SUPPORT[0] <= e.cross_height <= INNER_SUPPORT[1]
        if signed_assumption:
            options['near_zero'] = NearZeroReview(o.contract, o.bar_end, o.confirmed_at,
                                                  POLICY, e.cross_height, 'NEAR', 'CONTEMPORANEOUS')
    evaluated, legacy_scenario = _evaluate_volume(o, volume_scenario)
    result = evaluate_jm_15m_long_v5(evaluated, **options, volume_scenario=legacy_scenario)
    e = JmLongEntryEvidenceV6(**{f.name: getattr(result.evidence, f.name) for f in fields(JmLongEntryEvidenceV5)})
    e = replace(e, volume_scenario=volume_scenario, actual_volume=o.volume)
    additions = ()
    if use_inner_support_assumption and near_zero is None:
        e = replace(e, inner_support=INNER_SUPPORT, inner_support_evidence=INNER_SUPPORT_EVIDENCE)
        if signed_assumption:
            e = replace(e, near_zero_basis='SIGNED_INNER_SUPPORT_ASSUMPTION', near_zero_review=None)
            additions += ('SIGNED_INNER_SUPPORT_ASSUMPTION',)
    hypothetical = volume_scenario != 'ACTUAL'
    if volume_scenario in VOLUME_FRACTIONS:
        additions += (f'{volume_scenario}_VOLUME_COUNTERFACTUAL',)
    if recovery_review is not None:
        if ema_shape is not None or not _review_is_bound(recovery_review, o, e) or not _recovery_geometry(e):
            return JmLongEntryDecisionV6('WAIT_CONFIRMATION', ('EMA21_RECOVERY_REVIEW_IDENTITY_CLOCK_OR_FACTS_UNPROVEN',), e)
        e = replace(e, intrabar_recovery_basis=recovery_review.mode, intrabar_recovery_review=recovery_review)
    elif use_ema_shape_assumption and _recovery_geometry(e):
        e = replace(e, intrabar_recovery_basis='INTRABAR_RECOVERY_GEOMETRY_ASSUMPTION')
    if (e.near_zero == 'NEAR' and e.volume_relation is not None and e.daily_background == 'WEAK'
            and e.intrabar_recovery_basis and not ema_shape):
        basis = 'POST_HOC_EMA21_RECOVERY_REVIEW' if e.intrabar_recovery_basis == 'POST_HOC' else e.intrabar_recovery_basis
        counterfactual = (f'{volume_scenario}_VOLUME_COUNTERFACTUAL',) if hypothetical else ()
        return _conditional('OBSERVE', additions + counterfactual + (basis, 'WEAK_DAILY_WITH_UNSTEADY_15M_EMA21_RECOVERY'), e)

    if volume_review is not None:
        if (not _review_is_bound(volume_review, o, e) or e.volume_relation != 'LOWER'
                or (volume_review.scenario, volume_review.actual_volume, volume_review.previous_volume,
                    volume_review.evaluated_volume) != (volume_scenario, o.volume, e.previous_volume, e.evaluated_volume)
                or volume_review.assessment not in ('ACCEPTABLE', 'INSUFFICIENT')):
            return JmLongEntryDecisionV6('WAIT_CONFIRMATION', ('VOLUME_REVIEW_IDENTITY_CLOCK_OR_FACTS_UNPROVEN',), e)
        e = replace(e, reviewed_volume=volume_review)
        support = evaluate_jm_15m_long_v5(o, **options, volume_scenario='EQUAL_PREVIOUS')
        if support.conditional_action == 'OPEN_LONG':
            action = 'OPEN_LONG' if volume_review.assessment == 'ACCEPTABLE' else 'OBSERVE'
            return _conditional(action, additions + (f'{volume_review.mode}_SCOPED_VOLUME_REVIEW',), e)

    point = _ladder_point(e) if use_a9_volume_ladder_assumption and volume_review is None else None
    if point is not None:
        support = evaluate_jm_15m_long_v5(o, **options, volume_scenario='EQUAL_PREVIOUS')
        if support.conditional_action == 'OPEN_LONG':
            basis, action = point
            e = replace(e, volume_ladder_basis=basis)
            reasons = additions + (basis,)
            if action == 'OPEN_LONG':
                return _open_or_conditional(o, reasons, e)
            return _conditional(action, reasons, e)

    reasons = additions + result.reasons
    if result.intent is not None:
        return _open_or_conditional(o, reasons, e)
    all_reasons = tuple(dict.fromkeys(_post_hoc_reasons(e) + reasons))
    return JmLongEntryDecisionV6(result.status, all_reasons, e, conditional_action=result.conditional_action)
