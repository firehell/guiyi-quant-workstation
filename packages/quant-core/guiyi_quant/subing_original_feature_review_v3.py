"""Apply reviewed C3–C5 labels only to the six Original chart anchors."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from .subing_original_feature_review_v2 import (
    ChartScope, CrossChartFacts, CrossChartReview, NearZeroLabel, reviewed_label,
)


POLICY = 'subing_original_short_cases_review03_v3'
_ANCHORS = {
    'C3': ('jm', 'JM2401', '30m', '2023-08-14', '2023-08-15T15:00:00+00:00', '2023-11-13T02:15:00+00:00'),
    'C4': ('jm', 'JM2305', '60m', '2023-01-03', '2023-03-27T15:00:00+00:00', '2023-03-21T06:30:00+00:00'),
    'C5': ('sa', 'SA2309', '30m', '2023-03-27', '2023-04-14T15:00:00+00:00', '2023-07-12T15:00:00+00:00'),
}
_HEIGHTS = {
    'C3': (Decimal('2.288924021495257'), Decimal('22.139165110802796')),
    'C4': (Decimal('-3.2916168653353495'), Decimal('-19.555043887734584')),
    'C5': (Decimal('4.00716450173155'), Decimal('20.239895435901936')),
}
_C3_VOLUMES = {'A': (Decimal(6142), Decimal(16230)), 'B': (Decimal(6861), Decimal(15957))}
Panel = Literal['A', 'B']
VolumeScenario = Literal['ACTUAL', 'EQUAL_PREVIOUS']


@dataclass(frozen=True, slots=True)
class ReviewedChartCase:
    case_id: str
    panel: Panel
    review: CrossChartReview


@dataclass(frozen=True, slots=True)
class AssumedC3Context:
    contract: str
    higher_period_supports_short: bool
    other_entry_conditions_met: bool


@dataclass(frozen=True, slots=True)
class C3Outcome:
    volume_scenario: VolumeScenario
    actual_volume: Decimal
    previous_volume: Decimal
    evaluated_volume: Decimal
    conditional_action: Literal['OBSERVE', 'OPEN_SHORT', 'NO_OPEN_SHORT']
    premise: AssumedC3Context


def case_label(facts: CrossChartFacts, case: ReviewedChartCase, *, as_of: datetime) -> NearZeroLabel | None:
    """Read a label only for the same original panel and known review time."""
    anchor = _ANCHORS.get(case.case_id)
    if anchor is None or case.panel not in ('A', 'B'):
        return None
    product, contract, frequency, owned_since, a, b = anchor
    at = a if case.panel == 'A' else b
    label = 'NEAR' if case.panel == 'A' else 'FAR'
    height = _HEIGHTS[case.case_id][0 if case.panel == 'A' else 1]
    expected_event = f'{product}:{contract}:{owned_since}:{frequency}:{at}'
    if (facts.scope != ChartScope(product, frequency, 'SHORT') or facts.contract != contract
            or facts.bar_end != datetime.fromisoformat(at) or facts.signal_source != expected_event
            or facts.height_points != height or case.review.label != label
            or case.review.reviewed_at.utcoffset() is None or facts.confirmed_at >= case.review.reviewed_at):
        return None
    return reviewed_label(facts, case.review, as_of=as_of)


def evaluate_c3(
    facts: CrossChartFacts, case: ReviewedChartCase, *, as_of: datetime,
    actual_volume: Decimal, previous_volume: Decimal,
    scenario: VolumeScenario = 'ACTUAL', premise: AssumedC3Context | None = None,
) -> C3Outcome | None:
    """Compare the two approved C3 scenarios under the stated hypothetical premise."""
    if scenario not in ('ACTUAL', 'EQUAL_PREVIOUS'):
        raise ValueError('ORIGINAL_REVIEW03_VOLUME_SCENARIO')
    if (case.case_id != 'C3' or premise is None or premise.contract != facts.contract
            or premise.higher_period_supports_short is not True or premise.other_entry_conditions_met is not True):
        return None
    label = case_label(facts, case, as_of=as_of)
    if label is None:
        return None
    if (not all(isinstance(value, Decimal) and value.is_finite() for value in (actual_volume, previous_volume))
            or (actual_volume, previous_volume) != _C3_VOLUMES[case.panel] or facts.volume_relation != 'LOWER'
            or actual_volume / previous_volume != facts.volume_ratio):
        raise ValueError('ORIGINAL_REVIEW03_C3_VOLUME_FACT_MISMATCH')
    evaluated = actual_volume if scenario == 'ACTUAL' else previous_volume
    action = 'NO_OPEN_SHORT' if label == 'FAR' else 'OBSERVE' if scenario == 'ACTUAL' else 'OPEN_SHORT'
    return C3Outcome(scenario, actual_volume, previous_volume, evaluated, action, premise)
