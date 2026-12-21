from dataclasses import replace
from datetime import datetime
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original_feature_review_v2 import ChartScope, CrossChartFacts, CrossChartReview
from guiyi_quant.subing_original_feature_review_v3 import (
    AssumedC3Context, ReviewedChartCase, case_label, evaluate_c3,
)


REVIEWED_AT = datetime.fromisoformat('2026-12-12T21:38:05+08:00')


def case(case_id='C3', panel='A'):
    product, contract, frequency, owned_since, moment, height, current, previous = {
        ('C3', 'A'): ('jm', 'JM2401', '30m', '2023-08-14', '2023-08-15T15:00:00+00:00', '2.288924021495257',
                      6142, 16230),
        ('C3', 'B'): ('jm', 'JM2401', '30m', '2023-08-14', '2023-11-13T02:15:00+00:00', '22.139165110802796',
                      6861, 15957),
        ('C4', 'A'): ('jm', 'JM2305', '60m', '2023-01-03', '2023-03-27T15:00:00+00:00', '-3.2916168653353495',
                      15840, 7822),
        ('C5', 'B'): ('sa', 'SA2309', '30m', '2023-03-27', '2023-07-12T15:00:00+00:00', '20.239895435901936',
                      77276, 77117),
    }[case_id, panel]
    date = datetime.fromisoformat(moment)
    actual, prior = D(current), D(previous)
    facts = CrossChartFacts(
        ChartScope(product, frequency, 'SHORT'), contract, date, date,
        f'{product}:{contract}:{owned_since}:{frequency}:{moment}', 'archived-predecessor',
        D(height), D(1800), D(height) / D(1800), actual / prior, 'LOWER' if actual < prior else 'HIGHER', D(-4),
    )
    review = CrossChartReview(facts, REVIEWED_AT, f'sealed-review:{case_id}:{panel}', 'NEAR' if panel == 'A' else 'FAR')
    return facts, ReviewedChartCase(case_id, panel, review), dict(actual_volume=actual, previous_volume=prior)


def test_label_stays_unavailable_at_signal_time_and_bound_to_exact_panel():
    facts, review, _ = case()
    assert case_label(facts, review, as_of=facts.confirmed_at) is None
    assert case_label(facts, review, as_of=REVIEWED_AT) == 'NEAR'
    assert case_label(facts, replace(review, panel='B'), as_of=REVIEWED_AT) is None
    spoofed_time = replace(review, review=replace(review.review, reviewed_at=facts.confirmed_at))
    assert case_label(facts, spoofed_time, as_of=facts.confirmed_at) is None
    changed_height = replace(facts, height_points=facts.height_points / 2)
    assert case_label(changed_height, replace(review, review=replace(review.review, facts=changed_height)),
                      as_of=REVIEWED_AT) is None
    for wrong in (
        replace(facts, contract='JM2305'), replace(facts, scope=ChartScope('jm', '60m', 'SHORT')),
        replace(facts, scope=ChartScope('jm', '30m', 'LONG')), replace(facts, signal_source='other-anchor'),
        replace(facts, height_points=facts.height_points / 2),
    ):
        assert case_label(wrong, review, as_of=REVIEWED_AT) is None


@pytest.mark.parametrize(('panel', 'actual_action', 'counterfactual_action'), (
    ('A', 'OBSERVE', 'OPEN_SHORT'), ('B', 'NO_OPEN_SHORT', 'NO_OPEN_SHORT'),
))
def test_c3_compares_actual_and_equal_only_under_explicit_same_contract_premise(
    panel, actual_action, counterfactual_action,
):
    facts, review, volumes = case(panel=panel)
    premise = AssumedC3Context(facts.contract, True, True)
    kwargs = dict(as_of=REVIEWED_AT, **volumes)
    assert evaluate_c3(facts, review, **kwargs) is None
    assert evaluate_c3(facts, review, premise=replace(premise, contract='JM2305'), **kwargs) is None
    assert evaluate_c3(facts, review, premise=replace(premise, other_entry_conditions_met=False), **kwargs) is None
    observed = evaluate_c3(facts, review, premise=premise, **kwargs)
    equal = evaluate_c3(facts, review, premise=premise, scenario='EQUAL_PREVIOUS', **kwargs)
    assert (observed.conditional_action, equal.conditional_action) == (actual_action, counterfactual_action)
    assert observed.evaluated_volume == observed.actual_volume == equal.actual_volume == volumes['actual_volume']
    assert equal.evaluated_volume == equal.previous_volume == volumes['previous_volume']
    assert equal.premise == premise
    scaled = {key: value * 2 for key, value in volumes.items()}
    with pytest.raises(ValueError, match='ORIGINAL_REVIEW03_C3_VOLUME_FACT_MISMATCH'):
        evaluate_c3(facts, review, as_of=REVIEWED_AT, premise=premise, **scaled)


@pytest.mark.parametrize(('case_id', 'panel', 'label'), (('C4', 'A', 'NEAR'), ('C5', 'B', 'FAR')))
def test_c4_and_c5_only_add_intersection_labels(case_id, panel, label):
    facts, review, volumes = case(case_id, panel)
    premise = AssumedC3Context(facts.contract, True, True)
    assert case_label(facts, review, as_of=REVIEWED_AT) == label
    assert evaluate_c3(facts, review, as_of=REVIEWED_AT, premise=premise, **volumes) is None
