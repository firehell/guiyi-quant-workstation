from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from fractions import Fraction as F

from guiyi_quant.subing_original_entry31 import MarketCross
from guiyi_quant.subing_original_entry36 import Distance, VolatilityBar, estimate, finding, measured_distance
from tests.unit.subing_original.test_original_entry28 import AT
from tests.unit.subing_original.test_original_entry32 import _facts, _peer


def _bars(facts):
    contract = facts.market.contract
    return tuple(VolatilityBar(contract, at, at, at - timedelta(minutes=15), D(101), D(99), D(100))
                 for index in range(21, 0, -1) for at in (AT - timedelta(minutes=15 * index),))


def _distance(point, *, mean_tr=F(2), known_shift=timedelta()):
    market = point.market
    pts = abs(F(market.height))
    return Distance(point, (pts, pts / F(market.close), pts / mean_tr), mean_tr, market.previous_end,
                    market.previous_end + known_shift)


def test_prior_true_range_has_twenty_complete_steps_and_no_signal_bar():
    facts = _facts(height='1')
    cross = MarketCross(facts.market, facts.side)
    bars = _bars(facts)
    value = measured_distance(cross, bars)
    assert (value.mean_tr, value.values, value.volatility_at, value.volatility_known_at) == (
        F(2), (F(1), F(1, 1000), F(1, 2)), facts.market.previous_end, facts.market.previous_end)
    same = replace(bars[-1], end=AT, known=AT, high=D(200))
    assert measured_distance(cross, (*bars, same)) == value
    wide = replace(bars[-1], high=D(112), low=D(111), close=D(112))
    assert measured_distance(cross, (*bars[:-1], wide)).mean_tr == F(5, 2)
    for changed in (replace(bars[-1], known=AT), replace(bars[-1], contract='JM2601'),
                    replace(bars[-1], previous_end=AT - timedelta(minutes=45))):
        assert measured_distance(cross, (*bars[:-1], changed)).mean_tr is None
    assert measured_distance(cross, bars[1:]).mean_tr is None


def test_only_same_sign_direction_contract_and_strict_prior_crosses():
    facts = _facts(height='1')
    target = _distance(MarketCross(facts.market, facts.side))
    history = tuple(_distance(_peer(facts, minutes=i * 30, height=str(i + 4), side='LONG')) for i in range(1, 9))
    evidence = estimate(target, history, as_of=AT)
    assert (evidence.status, evidence.scales, len(evidence.references)) == ('NEAR', ('NEAR',) * 3, 8)
    unrelated = (_peer(facts, minutes=15, height='0.1', side='SHORT'),
                 _peer(facts, minutes=16, height='-0.1', side='LONG'),
                 _peer(facts, minutes=-15, height='0.1', side='LONG'))
    assert estimate(target, (*history, *map(_distance, unrelated)), as_of=AT) == evidence
    other = replace(history[0].cross.market, contract='JM2601')
    assert estimate(target, (*history, _distance(MarketCross(other, 'LONG'))), as_of=AT) == evidence
    late = replace(history[0].cross.market, confirmed_at=AT)
    assert estimate(target, (_distance(MarketCross(late, 'LONG')), *history[1:]), as_of=AT).reason == (
        'REFERENCE_CLOCK_OR_IDENTITY_UNPROVEN')
    assert estimate(target, history[1:], as_of=AT).reason == 'FEWER_THAN_EIGHT_SAME_SIGN_DIRECTION_CROSSES'
    assert estimate(target, history, as_of=AT - timedelta(seconds=1)).status == 'UNPROVEN'
    unconfirmed = replace(facts.market, confirmed_at=AT + timedelta(seconds=1))
    assert estimate(_distance(MarketCross(unconfirmed, 'LONG')), history, as_of=AT).status == 'UNPROVEN'
    late_volatility = replace(history[0], volatility_known_at=history[0].cross.market.bar_end)
    assert estimate(target, (late_volatility, *history[1:]), as_of=AT).reason == 'REFERENCE_PRIOR_VOLATILITY_UNPROVEN'


def test_scales_can_disagree_without_letting_volume_create_a_decision():
    facts = _facts(height='1')
    target = _distance(MarketCross(facts.market, facts.side), mean_tr=F(1, 100))
    history = tuple(_distance(_peer(facts, minutes=i * 30, height=str(i + 4), side='LONG')) for i in range(1, 9))
    evidence = estimate(target, history, as_of=AT)
    assert (evidence.status, evidence.scales) == ('UNPROVEN', ('NEAR', 'NEAR', 'FAR'))
    for amount in (None, D(30), D(100), D(200)):
        result = finding(facts, evidence, as_of=AT, hypothetical_volume=amount)
        assert (result.action, result.counterfactual, result.intent) == ('WAIT_EVIDENCE', amount is not None, None)
