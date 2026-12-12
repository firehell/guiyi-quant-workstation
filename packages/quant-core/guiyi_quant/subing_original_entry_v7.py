"""Original JM 15m long entry with Review 03's chart-scoped evidence."""
from __future__ import annotations

from dataclasses import dataclass, fields, replace
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from hashlib import sha256
import json
from typing import Literal

from guiyi_quant.subing_original.entry import DailyBackground, EntryObservation
from guiyi_quant.subing_original_entry_v6 import (
    JmLongEntryDecisionV6, JmLongEntryEvidenceV6, VolumeScenarioV6, evaluate_jm_15m_long_v6,
)

POLICY = 'original_jm_15m_long_review_v7'
NINETY_SEVEN = 'NINETY_SEVEN_PERCENT_PREVIOUS'
VolumeScenarioV7 = VolumeScenarioV6 | Literal['NINETY_SEVEN_PERCENT_PREVIOUS']
REVIEW_APPROVAL_SHA256 = '79a506c6cd63d5fb3071cb5463f636f9cdb236a0a5d6930719af82b0ca8054c4'
# Original sealed question and normalized 15m/D1 prefix, respectively.
APPROVED_EARLY_APPROACH = (
    '9d0b01265c1080be626a25c7e0a865d26ed26721325f0339656e0d60a81ecfe7',
    'a25d03fe8bb48152a803fd94f33dbb4ce4508122bef85c1399444bb12e4458eb',
)
APPROVED_97_VOLUME = (
    'b79ebd813bee72d2a8a3b5ee35f33cfe1aceadd19fcc54bb8b3fdb7bc668bb36',
    '705c96ec40ac74cc7080337e62fa7d809d582017225119120bd6747f54e74904',
)


@dataclass(frozen=True, slots=True)
class ChartBar:
    bar_end: datetime
    confirmed_at: datetime
    previous_bar_end: datetime | None
    low: Decimal
    close: Decimal
    ema21: Decimal
    volume: Decimal


@dataclass(frozen=True, slots=True)
class ChartPrefix:
    contract: str
    frequency: str
    signal_source_identity: str
    previous_source_identity: str
    bars: tuple[ChartBar, ...]
    macd_lines: tuple[Decimal, Decimal, Decimal, Decimal]
    daily_context: tuple[DailyBackground, ...]


@dataclass(frozen=True, slots=True)
class CompletedShapeFacts:
    suffix_ends: tuple[datetime, ...]
    suffix_lows: tuple[Decimal, ...]
    suffix_close_minus_ema21: tuple[Decimal, ...]
    trailing_moves_closer_from_below: int
    prefix_sha256: str


@dataclass(frozen=True, slots=True)
class RetrospectiveChartReview:
    """An approved interpretation of one chart rather than an entry action."""

    contract: str
    bar_end: datetime
    reviewed_at: datetime
    evidence_identity: str
    original_question_sha256: str
    chart_prefix_sha256: str
    assessment: Literal['EARLY_EMA_APPROACH', 'VOLUME_97_INSUFFICIENT']


@dataclass(frozen=True, slots=True)
class JmLongEntryEvidenceV7(JmLongEntryEvidenceV6):
    volume_scenario: VolumeScenarioV7 = 'ACTUAL'
    completed_shape: CompletedShapeFacts | None = None
    retrospective_chart_review: RetrospectiveChartReview | None = None


@dataclass(frozen=True, slots=True)
class JmLongEntryDecisionV7(JmLongEntryDecisionV6):
    evidence: JmLongEntryEvidenceV7
    policy: str = POLICY


def _aware(at):
    return isinstance(at, datetime) and at.utcoffset() is not None


def _positive(value):
    return isinstance(value, Decimal) and value.is_finite() and value > 0


def chart_prefix_sha256(prefix: ChartPrefix) -> str:
    bars = [[b.bar_end.isoformat(), b.confirmed_at.isoformat(),
             b.previous_bar_end.isoformat() if b.previous_bar_end else None,
             str(b.low), str(b.close), str(b.ema21), str(b.volume)] for b in prefix.bars]
    daily = [[bar.contract, bar.trading_day.isoformat(), bar.bar_end.isoformat(), bar.confirmed_at.isoformat(),
              str(bar.close), str(bar.ema21), bar.source_identity] for bar in prefix.daily_context]
    identity = [prefix.contract, prefix.frequency, prefix.signal_source_identity, prefix.previous_source_identity,
                bars, [str(value) for value in prefix.macd_lines], daily]
    return sha256(json.dumps(identity, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def _completed_shape(o, e, prefix):
    shape = e.ema_shape_observation
    if (prefix is None or len(prefix.bars) < 2 or shape is None or e.previous_source_identity is None
            or (prefix.contract, prefix.frequency, prefix.signal_source_identity, prefix.previous_source_identity)
            != (o.contract, o.frequency, e.source_identity, e.previous_source_identity)
            or prefix.macd_lines != (o.previous_dif, o.previous_dea, o.dif, o.dea)
            or prefix.daily_context != e.daily_context):
        return None
    bars = prefix.bars
    previous, current = bars[-2:]
    if ((current.bar_end, current.confirmed_at, current.previous_bar_end) != (o.bar_end, o.confirmed_at, o.previous_bar_end)
            or previous.confirmed_at != o.previous_confirmed_at
            or (current.low, current.close, current.ema21, current.volume) != (shape.current_low, o.close, o.ema21, o.volume)
            or (previous.close, previous.ema21, previous.volume) != (
                shape.previous_close, o.ema21 - e.local_ema21_change, e.previous_volume,
            )):
        return None
    if any(not _aware(b.bar_end) or not _aware(b.confirmed_at) or b.bar_end > b.confirmed_at
           or b.previous_bar_end is not None and (not _aware(b.previous_bar_end) or b.previous_bar_end >= b.bar_end)
           or not all(_positive(v) for v in (b.low, b.close, b.ema21, b.volume)) or b.low > b.close
           for b in bars):
        return None
    if any(right.previous_bar_end != left.bar_end or left.bar_end >= right.bar_end
           or left.confirmed_at >= right.confirmed_at for left, right in zip(bars, bars[1:])):
        return None
    start = len(bars) - 1
    while start and bars[start - 1].low < bars[start].low:
        start -= 1
    suffix = bars[start:]
    gaps = tuple(bar.close - bar.ema21 for bar in suffix)
    latest_nearer = 0
    for left, right in reversed(tuple(zip(gaps, gaps[1:]))):
        if not left < right < 0:
            break
        latest_nearer += 1
    return CompletedShapeFacts(tuple(b.bar_end for b in suffix), tuple(b.low for b in suffix), gaps,
                               latest_nearer, chart_prefix_sha256(prefix))


def _review_is_bound(o, shape, review):
    approved = {'EARLY_EMA_APPROACH': ('A12', *APPROVED_EARLY_APPROACH),
                'VOLUME_97_INSUFFICIENT': ('A15', *APPROVED_97_VOLUME)}
    rule = approved.get(review.assessment)
    return (shape is not None and rule is not None and review.evidence_identity == f'{REVIEW_APPROVAL_SHA256}:{rule[0]}'
            and _aware(review.reviewed_at) and review.reviewed_at > o.confirmed_at
            and (review.original_question_sha256, review.chart_prefix_sha256) == rule[1:]
            and (review.contract, review.bar_end, review.chart_prefix_sha256)
            == (o.contract, o.bar_end, shape.prefix_sha256))


def _evaluate_97(o, base, options):
    e = base.evidence
    if e.cross != 'GOLDEN' or e.near_zero == 'FAR' or e.confirmed_range or not _positive(e.previous_volume):
        return base, replace(e, volume_scenario=NINETY_SEVEN, evaluated_volume=None, volume_ratio=None, volume_relation=None)
    quantity = (e.previous_volume * Decimal('.97')).to_integral_value(rounding=ROUND_HALF_UP)
    changed = evaluate_jm_15m_long_v6(replace(o, volume=quantity), **(options | {'use_a9_volume_ladder_assumption': False}))
    return changed, replace(changed.evidence, volume_scenario=NINETY_SEVEN, actual_volume=o.volume)


def evaluate_jm_15m_long_v7(
    observation: EntryObservation, *, chart_prefix: ChartPrefix | None = None,
    chart_review: RetrospectiveChartReview | None = None, volume_scenario: VolumeScenarioV7 = 'ACTUAL', **v6_options,
) -> JmLongEntryDecisionV7:
    """Keep independent market evidence separate from a reviewed exception on its original chart."""
    o = observation
    baseline_scenario = 'ACTUAL' if volume_scenario == NINETY_SEVEN else volume_scenario
    result = evaluate_jm_15m_long_v6(o, volume_scenario=baseline_scenario, **v6_options)
    shape = _completed_shape(o, result.evidence, chart_prefix)
    base = result.evidence
    if volume_scenario == NINETY_SEVEN:
        if v6_options.get('volume_review') is not None:
            base = replace(base, volume_scenario=NINETY_SEVEN, evaluated_volume=None, volume_ratio=None, volume_relation=None)
            e = JmLongEntryEvidenceV7(**{f.name: getattr(base, f.name) for f in fields(JmLongEntryEvidenceV6)},
                                     completed_shape=shape)
            return JmLongEntryDecisionV7('WAIT_CONFIRMATION', ('VOLUME_97_LEGACY_VOLUME_REVIEW_NOT_APPLICABLE',), e)
        result, base = _evaluate_97(o, result, v6_options)
    e = JmLongEntryEvidenceV7(**{f.name: getattr(base, f.name) for f in fields(JmLongEntryEvidenceV6)},
                             completed_shape=shape)
    counterfactual = (f'{NINETY_SEVEN}_VOLUME_COUNTERFACTUAL',) if volume_scenario == NINETY_SEVEN else ()
    if chart_review is not None:
        if not _review_is_bound(o, shape, chart_review):
            return JmLongEntryDecisionV7('WAIT_CONFIRMATION', counterfactual + ('CHART_REVIEW_IDENTITY_OR_CLOCK_UNPROVEN',), e)
        e = replace(e, retrospective_chart_review=chart_review)
        if e.cross != 'GOLDEN' or e.near_zero != 'NEAR' or e.confirmed_range or e.volume_relation is None:
            return JmLongEntryDecisionV7('WAIT_CONFIRMATION', counterfactual + result.reasons, e)
        if chart_review.assessment == 'EARLY_EMA_APPROACH':
            facts_support = (e.daily_background == 'WEAK' and e.local_ema21_change < 0
                             and len(shape.suffix_lows) > 1 and shape.trailing_moves_closer_from_below > 0
                             and shape.suffix_close_minus_ema21[0] < shape.suffix_close_minus_ema21[-1] < 0)
            if facts_support and (volume_scenario, e.volume_relation) in (('ACTUAL', 'LOWER'), ('EQUAL_PREVIOUS', 'EQUAL')):
                action = 'OPEN_LONG' if volume_scenario == 'EQUAL_PREVIOUS' else 'OBSERVE'
                return JmLongEntryDecisionV7('WAIT_CONFIRMATION', ('POST_HOC_ORIGINAL_CHART_EARLY_EMA_APPROACH',), e,
                                             conditional_action=action)
        elif chart_review.assessment == 'VOLUME_97_INSUFFICIENT' and volume_scenario == NINETY_SEVEN:
            supported = evaluate_jm_15m_long_v6(o, volume_scenario='EQUAL_PREVIOUS', **v6_options)
            if e.volume_relation == 'LOWER' and supported.conditional_action == 'OPEN_LONG':
                return JmLongEntryDecisionV7('WAIT_CONFIRMATION', counterfactual + ('POST_HOC_ORIGINAL_CHART_97_VOLUME_REVIEW',), e,
                                             conditional_action='OBSERVE')
        return JmLongEntryDecisionV7('WAIT_CONFIRMATION', counterfactual + ('CHART_REVIEW_SCENARIO_OR_FACTS_UNPROVEN',), e)
    if volume_scenario == NINETY_SEVEN:
        if result.intent is not None:
            return JmLongEntryDecisionV7('WAIT_CONFIRMATION', counterfactual + ('VOLUME_97_BOUNDARY_UNCONFIRMED',), e)
        return JmLongEntryDecisionV7(result.status, counterfactual + result.reasons, e,
                                     conditional_action=result.conditional_action)
    intent = replace(result.intent, decision_id=result.intent.decision_id.replace(result.policy, POLICY, 1)) if result.intent else None
    return JmLongEntryDecisionV7(result.status, result.reasons, e, intent=intent, conditional_action=result.conditional_action)
