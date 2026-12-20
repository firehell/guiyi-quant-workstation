from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original.entry import EntryObservation
from guiyi_quant.subing_original.exits import ExitObservation
from guiyi_quant.subing_original_feature_review_v2 import (
    ChartScope, CrossChartReview, cross_chart_facts, previous_extreme_broken, reviewed_label, seen_labels,
)
from guiyi_quant.subing_original_position_v2 import first_reduction_quantity, size_from_stop_risk
from guiyi_quant.subing_original_priority_v2 import Funding, HigherDirection, Opportunity, ReviewedOrder, evaluate_priority


AT = datetime(2023, 2, 1, 7, tzinfo=UTC)
PREVIOUS = AT - timedelta(minutes=30)


def chart(product='jm', *, side='SHORT', frequency='30m'):
    signed = 1 if side == 'SHORT' else -1
    observation = EntryObservation(
        product, f'{product.upper()}2305', frequency, AT.date(), AT, AT, f'cross:{product}',
        cross='DEATH' if side == 'SHORT' else 'GOLDEN', dif=D(-3 * signed), dea=D(0),
        previous_dif=D(1 * signed), previous_dea=D(0),
        previous_bar_end=PREVIOUS, previous_confirmed_at=PREVIOUS, previous_source_identity=f'prior:{product}',
        volume=D(150), previous_volume=D(100), close=D(1000), ema21=D(1025),
    )
    return observation, cross_chart_facts(observation, as_of=AT)


def funding(capital, risk, *, currency='CNY', known_at=AT):
    return Funding(D(capital), D(risk), currency, known_at, 'funding-source')


def opportunity(product, *, direction='DOWN', capital='60', risk='20'):
    _, frame = chart(product)
    higher = HigherDirection(frame.contract, '60m', PREVIOUS, PREVIOUS, 'upper-source', direction)
    return Opportunity(f'cross:{product}', frame, higher, funding(capital, risk))


def test_chart_orientation_preserves_volume_and_independent_scope():
    obs, short = chart()
    _, long = chart(side='LONG')
    assert short.scope == ChartScope('jm', '30m', 'SHORT')
    assert long.scope == ChartScope('jm', '30m', 'LONG')
    assert short.height_points == long.height_points == 0
    assert short.height_over_close == 0
    assert short.volume_ratio == D('1.5')
    assert short.volume_relation == 'HIGHER'
    assert short.close_minus_ema21 == D(-25)
    assert cross_chart_facts(replace(obs, previous_volume=D(0)), as_of=AT).volume_relation == 'ZERO_BASELINE'
    assert cross_chart_facts(replace(obs, completed=False), as_of=AT) is None
    assert cross_chart_facts(replace(obs, previous_confirmed_at=AT), as_of=AT) is None
    assert cross_chart_facts(obs, as_of=PREVIOUS) is None


def test_manual_labels_are_tied_to_actual_scope_and_known_time():
    _, short = chart()
    _, long = chart(side='LONG')
    _, hour = chart(frequency='60m')
    later = AT + timedelta(days=1)
    near = CrossChartReview(short, later, 'case-near', 'NEAR')
    conflicting = CrossChartReview(short, later, 'case-conflicting', 'FAR')
    far_anchor = replace(short, bar_end=PREVIOUS, confirmed_at=PREVIOUS, height_points=D(-12))
    far = CrossChartReview(far_anchor, later, 'case-far', 'FAR')
    assert reviewed_label(short, near, as_of=AT) is None
    assert reviewed_label(short, near, as_of=later) == 'NEAR'
    assert reviewed_label(long, near, as_of=later) is None
    assert reviewed_label(hour, near, as_of=later) is None
    assert seen_labels(short.scope, (near, conflicting), as_of=later) == frozenset()
    assert seen_labels(short.scope, (near, far), as_of=later) == frozenset({'NEAR', 'FAR'})
    assert seen_labels(hour.scope, (near, far), as_of=later) == frozenset()


def test_short_exit_fact_is_a_strict_previous_high_comparison():
    bar = ExitObservation('jm', 'JM2305', '30m', AT, AT, D(105), PREVIOUS, D(90), D(104))
    assert previous_extreme_broken(bar, 'SHORT', as_of=AT) is True
    assert previous_extreme_broken(bar, 'LONG', as_of=AT) is False
    assert previous_extreme_broken(replace(bar, close=D(104)), 'SHORT', as_of=AT) is False
    assert previous_extreme_broken(replace(bar, previous_bar_end=None), 'SHORT', as_of=AT) is None
    assert previous_extreme_broken(bar, 'SHORT', as_of=PREVIOUS) is None


def test_stop_budget_sizes_variable_positions_and_leaves_odd_first_reductions_open():
    sized = size_from_stop_risk(risk_budget=D(550), stop_distance=D(2), multiplier=D(25))
    assert (sized.quantity, sized.stop_loss_per_lot, sized.planned_stop_loss) == (11, D(50), D(550))
    assert size_from_stop_risk(risk_budget=D('49.9'), stop_distance=D(2), multiplier=D(25)).quantity == 0
    assert [first_reduction_quantity(q) for q in (1, 4, 6, 8, 12)] == [None, 1, None, 2, 3]
    with pytest.raises(ValueError, match='ORIGINAL_REDUCTION_QUANTITY_INVALID'):
        first_reduction_quantity(True)
    with pytest.raises(ValueError, match='ORIGINAL_STOP_RISK_INPUT_INVALID'):
        size_from_stop_risk(risk_budget=D(550), stop_distance=D(0), multiplier=D(25))


def test_higher_direction_precedes_other_same_time_factors_and_funding_limits():
    supported = opportunity('jm', capital='61')
    unsupported = opportunity('rb', direction='UP', capital='50')
    outcome = evaluate_priority((unsupported, supported), funding('100', '26'), as_of=AT)
    assert [(row.opportunity_id, row.status) for row in outcome] == [
        ('cross:jm', 'FUNDS_AVAILABLE'), ('cross:rb', 'SKIP_INSUFFICIENT_FUNDS'),
    ]
    simultaneous = replace(supported, higher=replace(supported.higher, confirmed_at=AT))
    mixed_units = replace(unsupported, required=funding('50', '20', currency='USD'))
    for unavailable in ((simultaneous, unsupported), (supported, mixed_units)):
        assert {row.status for row in evaluate_priority(unavailable, funding('100', '26'), as_of=AT)} == {
            'WAIT_EVIDENCE',
        }


def test_insufficient_peer_funding_needs_an_explicit_same_batch_order():
    first, second = opportunity('jm'), opportunity('rb')
    lower = opportunity('sa', direction='UP', capital='30', risk='10')
    capital = funding('100', '26')
    wait = evaluate_priority((second, first, lower), capital, as_of=AT)
    assert [row.reason for row in wait] == [
        'PEER_ORDER_UNCONFIRMED', 'PEER_ORDER_UNCONFIRMED', 'EARLIER_PRIORITY_UNRESOLVED',
    ]
    later = AT + timedelta(minutes=1)
    order = ReviewedOrder(('cross:rb', 'cross:jm', 'cross:sa'), later, 'manual-source', 'reviewed-cross-volume-risk')
    with pytest.raises(ValueError, match='ORIGINAL_PRIORITY_REVIEW_UNPROVEN'):
        evaluate_priority((first, second, lower), capital, as_of=AT, reviewed_order=order)
    ranked = evaluate_priority((first, second, lower), capital, as_of=later, reviewed_order=order)
    assert [(row.opportunity_id, row.status) for row in ranked] == [
        ('cross:rb', 'FUNDS_AVAILABLE'), ('cross:jm', 'SKIP_INSUFFICIENT_FUNDS'),
        ('cross:sa', 'SKIP_INSUFFICIENT_FUNDS'),
    ]
    incomplete = replace(second, frame=replace(second.frame, volume_ratio=None))
    with pytest.raises(ValueError, match='ORIGINAL_PRIORITY_REVIEW_UNPROVEN'):
        evaluate_priority((first, incomplete, lower), capital, as_of=later, reviewed_order=order)
