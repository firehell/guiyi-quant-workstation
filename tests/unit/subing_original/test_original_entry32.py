from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original_entry31 import MarketCross
from guiyi_quant.subing_original_entry32 import CrossPrefix, estimate_relative_geometry, evaluate_relative_prefix
from scripts.research import subing_original_combined31 as joined
from scripts.research import subing_original_entry32 as study
from tests.unit.subing_original.test_original_entry28 import AT, average, market


def _facts(height='15', close='1000', side='LONG'):
    from guiyi_quant.subing_original_entry28 import EntryFacts

    target = replace(market(frequency='15m', height=height), close=D(close),
                     previous_local_ema=D(999 if side == 'LONG' else 1001))
    return EntryFacts(target, side, 'EMA21', (average(target, '30m', slope='1'), average(target, '60m', slope='1')))


def _peer(target, *, minutes, height, side, close='1000'):
    at = target.market.bar_end - timedelta(minutes=minutes)
    before = at - timedelta(minutes=15)
    row = replace(target.market, bar_end=at, confirmed_at=at, previous_end=before, previous_confirmed_at=before,
                  height=D(height), close=D(close), source=f'bar:{at}', previous_source=f'bar:{before}')
    return MarketCross(row, side)


def _prefix(facts, *crosses):
    target = facts.market
    return CrossPrefix(target.product, target.contract, target.frequency, target.previous_end, 'source:known', crosses)


def test_recent_opposite_pair_can_cross_zero_and_come_from_same_trading_day():
    near = _facts()
    previous = (_peer(near, minutes=45, height='70', side='LONG'),
                _peer(near, minutes=30, height='-35', side='SHORT'))
    prefix = _prefix(near, *previous)
    for qty in (None, D(45), D(90), D(100)):
        relative, decision = evaluate_relative_prefix(near, prefix, as_of=AT, hypothetical_volume=qty)
        assert (relative.geometry, relative.references) == ('NEAR', previous)
        assert (decision.action, decision.intent) == ('OPEN_LONG', None)
    far = _facts('-110')
    relative, decision = evaluate_relative_prefix(far, prefix, as_of=AT)
    assert (relative.geometry, decision.action) == ('FAR', 'DO_NOT_OPEN')
    between = _facts('50')
    assert evaluate_relative_prefix(between, prefix, as_of=AT)[0].reason == 'RELATIVE_BETWEEN_OR_DISTANCE_DISAGREEMENT'
    split = _facts('15', close='100')
    assert estimate_relative_geometry(split, prefix, as_of=AT).geometry == 'UNPROVEN'
    equal = _facts('35')
    assert estimate_relative_geometry(equal, prefix, as_of=AT).geometry == 'UNPROVEN'


def test_late_latest_cross_cannot_be_skipped_and_copied_facts_cannot_fill_a_gap():
    target = _facts()
    a = _peer(target, minutes=75, height='70', side='LONG')
    b = _peer(target, minutes=45, height='-35', side='SHORT')
    c = _peer(target, minutes=30, height='34', side='LONG')
    late = replace(c, market=replace(c.market, confirmed_at=AT))
    assert estimate_relative_geometry(target, _prefix(target, a, b, late), as_of=AT).reason == (
        'RELATIVE_PRIOR_CROSS_NOT_YET_CONFIRMED')
    assert estimate_relative_geometry(target, _prefix(target, a, b, c), as_of=AT).geometry == 'NEAR'
    wrong_contract = replace(c, market=replace(c.market, contract='JM2601'))
    assert estimate_relative_geometry(target, _prefix(target, a, b, wrong_contract), as_of=AT).reason == (
        'RELATIVE_INVALID_CROSS_SOURCE')
    wrong_side = replace(c, side='SHORT')
    assert estimate_relative_geometry(target, _prefix(target, a, b, wrong_side), as_of=AT).reason == (
        'RELATIVE_COMPLETE_PREVIOUS_SWING_REQUIRED')
    stale = replace(_prefix(target, a, b, c), covered_through=AT - timedelta(minutes=30))
    assert estimate_relative_geometry(target, stale, as_of=AT).reason == 'RELATIVE_ADJACENT_MARKET_PREFIX_UNPROVEN'
    assert estimate_relative_geometry(target, _prefix(target, a, a), as_of=AT).geometry == 'UNPROVEN'


def test_full_and_strict_market_prefix_match_and_a27_still_has_priority():
    from tests.unit.subing_original.test_original_entry29 import adjacent

    target = _facts('-15', side='SHORT')
    a = _peer(target, minutes=45, height='70', side='LONG')
    b = _peer(target, minutes=30, height='-35', side='SHORT')
    future = _peer(target, minutes=-15, height='1', side='LONG')
    blocked = adjacent(target.market, '30m', close='0.5')
    clipped = evaluate_relative_prefix(target, _prefix(target, a, b), as_of=AT, adjacent=blocked)
    opened = evaluate_relative_prefix(target, _prefix(target, a, b, future), as_of=AT, adjacent=blocked)
    assert clipped == opened
    assert (opened[0].geometry, opened[1].action, opened[1].reason) == (
        'NEAR', 'DO_NOT_OPEN', 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE')


def test_training_prefix_rejects_missing_and_replaced_signal_inputs():
    known = joined.risk.TICK
    end = tuple(AT + n * timedelta(minutes=15) for n in range(3))
    prev = AT - timedelta(minutes=15)
    day = AT.date()
    warm = SimpleNamespace(bar_end=prev, confirmed_at=prev + known, dif=1.0, dea=2.0)
    data = {at: dict(dif=value, dea=2.0, volume='85') for at, value in zip(end, (3.0, 1.0, 3.0), strict=True)}
    inputs = []
    for index, at in enumerate(end):
        target = _facts(side='LONG' if index != 1 else 'SHORT')
        before = at - timedelta(minutes=15)
        value = data[at]['dif']
        height = cross_point((4.0 - value, 2.0), value, 2.0).height
        facts = replace(target, market=replace(target.market, bar_end=at, confirmed_at=at + known, previous_end=before,
                                              previous_confirmed_at=before + known, close=D(990), height=D(str(height)),
                                              source=f'source:{at}', previous_source=f'source:{before}'))
        inputs.append((facts, None))
    index = {at: SimpleNamespace(received_at=at, execution=SimpleNamespace(bar=SimpleNamespace(close=D(990), trading_day=day)))
             for at in end}
    work = SimpleNamespace(data=(None, {day: {'15m': SimpleNamespace(management_ends=end)}},
                                {'15m': (warm,)}, {'15m': data}, {'15m.json': 'source'}),
                           index=index)
    prefixes = study.training_prefixes(work, inputs)
    assert [len(prefixes[at].crosses) for at in end] == [0, 1, 2]
    with pytest.raises(ValueError, match='TRAINING_CROSS_COVERAGE'):
        study.training_prefixes(work, (inputs[0], inputs[2]))
    with pytest.raises(ValueError, match='TRAINING_CROSS_COVERAGE'):
        study.training_prefixes(work, (inputs[0], (replace(inputs[1][0], side='LONG'), None), inputs[2]))
