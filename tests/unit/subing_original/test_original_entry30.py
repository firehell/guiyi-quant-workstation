from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original_entry28 import EntryFacts, GeometryAnchor
from guiyi_quant.subing_original_entry30 import ReviewedGeometry, evaluate_entry
from tests.unit.subing_original.test_original_entry28 import AT, average, market
from tests.unit.subing_original.test_original_entry29 import adjacent


AUDIT = AT + timedelta(days=4)


def test_historical_replay_never_borrows_a_label_returned_after_the_decision():
    local = market(frequency='15m')
    target = EntryFacts(local, 'SHORT', 'EMA21')
    witness = adjacent(local, '30m')
    donor = GeometryAnchor('A30', market(-1, frequency='15m', height='-4'), 'SHORT', 'NEAR')
    later_answer = ReviewedGeometry(donor, AT + timedelta(days=1), 'receipt:A30')
    result = evaluate_entry(target, (later_answer,), as_of=AT + timedelta(days=2), adjacent=witness)
    assert (result.action, result.geometry, result.near_donors) == ('WAIT_EVIDENCE', 'UNPROVEN', ())
    current = evaluate_entry(target, (later_answer,), as_of=AT, adjacent=witness,
                             mode='CURRENT_RULE_EARLIER_MARKET_DAYS', calibration_as_of=AUDIT)
    assert (current.action, current.geometry, current.near_donors, current.intent) == (
        'OPEN_SHORT', 'NEAR', ('A30',), None)
    known_prior = replace(later_answer, known_by=AT - timedelta(minutes=1))
    assert evaluate_entry(target, (known_prior,), as_of=AT, adjacent=witness).action == 'OPEN_SHORT'


def test_later_market_donor_requires_retrospective_mode_and_an_independently_answered_chart():
    local = market(frequency='15m')
    target = EntryFacts(local, 'SHORT', 'EMA21')
    upper = adjacent(local, '30m')
    same = ReviewedGeometry(GeometryAnchor('target', local, 'SHORT', 'NEAR'), AUDIT, 'answer:own')
    later = ReviewedGeometry(GeometryAnchor('later', market(1, frequency='15m', height='-5'), 'SHORT', 'NEAR'),
                             AUDIT, 'answer:later')
    opposite_axis = replace(later, anchor=replace(later.anchor, identity='A31', market=market(1, frequency='15m', height='5')))
    wrong_side = replace(later, anchor=replace(later.anchor, identity='long', side='LONG'))
    known = same, later, opposite_axis, wrong_side
    earlier = evaluate_entry(target, known, as_of=AT, adjacent=upper, mode='CURRENT_RULE_EARLIER_MARKET_DAYS',
                             calibration_as_of=AUDIT)
    retrospective = evaluate_entry(target, known, as_of=AT, adjacent=upper, mode='RETROSPECTIVE_OTHER_DAYS',
                                    calibration_as_of=AUDIT)
    assert (earlier.geometry, earlier.near_donors) == ('UNPROVEN', ())
    assert (retrospective.geometry, retrospective.near_donors) == ('NEAR', ('later',))


def test_positive_geometry_uses_distinct_approval_bounds_and_leaves_midpoint_unclassified():
    base = market(frequency='15m', height='12')
    target = EntryFacts(replace(base, previous_local_ema=D('999')), 'LONG', 'EMA21',
                        (average(base, '30m', slope='1'), average(base, '60m', slope='1')))
    near = ReviewedGeometry(GeometryAnchor('A28', market(-2, frequency='15m', height='14'), 'LONG', 'NEAR'), AUDIT, 'receipt:A28')
    far = ReviewedGeometry(GeometryAnchor('A29', market(-1, frequency='15m', height='19'), 'LONG', 'FAR'), AUDIT, 'receipt:A29')

    def result(points, volume):
        return evaluate_entry(replace(target, market=replace(target.market, height=D(points))), (near, far),
                              as_of=AT, mode='CURRENT_RULE_EARLIER_MARKET_DAYS', calibration_as_of=AUDIT,
                              hypothetical_volume=volume)

    assert [result('12', qty).action for qty in (None, D(89), D(100), D(115))] == ['OPEN_LONG'] * 4
    assert result('16', D(89)).action == 'WAIT_EVIDENCE'
    assert result('20', D(89)).reason == 'A23_FAR_CROSS_NO_ENTRY'
    assert result('20', D(89)).far_donors == ('A29',)


def test_review_clock_is_explicit_and_witness_cannot_predate_its_market_bar():
    target = EntryFacts(market(), 'SHORT', 'EMA21')
    with pytest.raises(ValueError, match='POINT_IN_TIME_USES_DECISION_CLOCK'):
        evaluate_entry(target, (), as_of=AT, calibration_as_of=AUDIT)
    with pytest.raises(ValueError, match='CALIBRATION_CLOCK_REQUIRED'):
        evaluate_entry(target, (), as_of=AT, mode='CURRENT_RULE_EARLIER_MARKET_DAYS')
    witness = ReviewedGeometry(GeometryAnchor('wrong', market(-1), 'SHORT', 'NEAR'), AT - timedelta(days=2), 'bad')
    with pytest.raises(ValueError, match='INVALID_ANSWER_WITNESS'):
        evaluate_entry(target, (witness,), as_of=AT)
