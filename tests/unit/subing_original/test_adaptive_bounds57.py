from datetime import datetime, timedelta, timezone
from fractions import Fraction
from hashlib import sha256
import json

from scripts.research import subing_adaptive_bounds57 as b


AT = datetime(2025, 2, 13, 2, tzinfo=timezone.utc)
GROUP = ('jm', '15m', 'LONG', 'POS')


def _anchor(name, ratio, label, *, contract='JM2505', offset=0, delay=1, received=None, group=GROUP):
    when = AT + timedelta(minutes=offset)
    key = (group[0], contract, group[1], str(when.date()), when.isoformat(), group[2])
    clock = 'EARLY_ACK' if received is not None else 'ANSWER_RECEIPT_UNPROVEN'
    return b.Anchor(key, (name,), group, when, when + timedelta(microseconds=delay), Fraction(ratio), label,
                    None if received is None else AT + timedelta(minutes=received), clock, None)


def test_bounds_include_equal_votes_preserve_missing_classes_and_abstain_on_conflict():
    near = _anchor('N', '2', 'NEAR', offset=-4)
    far = _anchor('F', '3', 'FAR', offset=-3)
    overlapping_far = _anchor('F-overlap', '1', 'FAR', offset=-1)
    assert b.bounds(Fraction(2), [near, far])['verdict'] == 'NEAR'
    assert b.bounds(Fraction(3), [near, far])['verdict'] == 'FAR'
    assert b.bounds(Fraction('2.5'), [near, far])['reason'] == 'NO_REACHING_BOUND'
    assert b.bounds(Fraction(2), [near])['far_count'] == 0
    result = b.bounds(Fraction(1), [near, overlapping_far])
    assert result['overlap'] and result['reason'] == 'CONFLICTING_VOTES'
    assert result['near_voters'] == [('N',)] and result['far_voters'] == [('F-overlap',)]


def test_choose_observed_only_older_months_and_verified_answer_clock():
    target = _anchor('T', '2', 'NEAR')
    known = _anchor('N', '3', 'NEAR', offset=-4, received=-2)
    late = _anchor('late', '3', 'NEAR', offset=-3, received=1)
    exact = _anchor('exact', '2', 'NEAR', offset=-1, delay=60_000_000)
    future = _anchor('future', '5', 'FAR', offset=2)
    expired = _anchor('expired', '5', 'FAR', contract='JM2501', offset=-300)
    same_instant_expiry = _anchor('expiry', '5', 'FAR', contract='JM2412', offset=-600)
    unclear = _anchor('unclear', '5', 'FAR', contract='JM2411', offset=-600)
    other_side = _anchor('OTHER', '5', 'FAR', group=(*GROUP[:2], 'SHORT', GROUP[-1]), offset=-2)
    points = (target, known, late, exact, future, expired, same_instant_expiry, unclear, other_side)
    clocks = {p.key: None for p in points} | {expired.key: AT - timedelta(days=1), same_instant_expiry.key: AT}
    eligible = b._eligible(target, points, clocks)
    assert eligible['same_month_prior'] == [known, late]
    assert eligible['retired_month_prior'] == [expired]
    assert eligible['same_month_leave_one'] == [known, late, exact, future]
    assert eligible['pooled_leave_one'] == list(points[1:-1])
    assert eligible['received_prior'] == [known]


def test_projection_keeps_existing_slopes_and_range_evidence():
    old = dict(reason='LOCAL_AVERAGE_NOT_WITH_TRADE', geometry_reason='NOT_KNOWN', first='LOCAL_SLOPE',
               action='DO_NOT_OPEN', range_reason='P17_RANGE_EXIT_CONFIRMED')
    assert b._action(old, 'NEAR', 'LONG')['first'] == 'LOCAL_SLOPE'
    eligible = dict(old, reason=old['geometry_reason'], range_reason='P18_UNPROVEN')
    assert b._action(eligible, 'NEAR', 'LONG')['action'] == 'WAIT_OPENING_RANGE'
    assert b._action(eligible, 'FAR', 'LONG')['action'] == 'DO_NOT_OPEN'


def test_reproduce_fixed_report_using_frozen_lifecycle_readback(tmp_path):
    evidence = '1e8f31b1c51b36a2b56adf07c7a33bc688c56635526a72046abc40b3168514d7'
    raw = (b.OUTPUT / f'{evidence}.json').read_bytes()
    assert sha256(raw).hexdigest() == evidence
    result = json.loads(raw)
    assert b.study(tmp_path, markets=result['lifecycle']).read_bytes() == raw
    assert result['pairs']['counts']['SAME_CONTRACT/ORDERED'] == 57
    assert result['scores']['same_month_prior'] == {'ABSTAIN': 34, 'MATCH': 20}
    assert result['scores']['received_prior'] == {'ABSTAIN': 54}
    assert result['scores']['retired_month_prior'] == {'ABSTAIN': 37, 'MATCH': 16, 'DISAGREE': 1}
    assert result['real_volume_scores']['same_month_prior']['original'] == {'DISAGREE': 7, 'MATCH': 7}
