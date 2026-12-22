"""Synthetic physical minutes. No account or data-store access."""
from copy import deepcopy
from dataclasses import replace
from decimal import Decimal as D, localcontext
import json

import pytest

from scripts.research import subing_evolve_amount as amount
from scripts.research import subing_relearn_vwap as original
from tests.unit.subing_original.test_relearn_vwap import KEY, MINUTE, OPEN, sample


def tape(side='LONG', zero=0):
    inputs, events = sample(side, zero=zero)
    for e in events:
        e.update(reason='PASS', action='OPEN', kind='CROSS', cross_at=e['at'], light=False)
        e['facts']['supports'] = dict(midpoint=None, macd=True, volume=True, breakout=False)
    return inputs, events


def quote(inputs, index, value):
    packet = inputs[0][0][1]
    at = OPEN + index * MINUTE
    packet.minutes[at] = replace(packet.minutes[at], turnover=value)


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_narrower_condition_retains_both_original_evidence_sources(side):
    inputs, events = tape(side)
    saved = deepcopy((inputs, events))
    raw = original.observe(inputs, events)
    with localcontext() as ctx:
        ctx.prec = 6
        rows = amount.derive(inputs, events)
    assert (inputs, events) == saved and json.loads(json.dumps(rows)) == rows
    for old, row in zip(raw, rows, strict=True):
        amount.verify(row)
        line = row['line']
        for a, b in ((line, old), (line['opening'], old['opening']), (line['previous'], old['previous'])):
            if a:
                assert a['ohlcv'] == b['bounds'] and a['reason'] == 'VERIFIED' and a['vwap'] == b['vwap']
                assert a['amount']['available'] and a['amount']['reason'] == 'ASSUMED_ONE_TICK'
                assert a['amount']['tick'] == '0.5'
    first, second, morning, tomorrow = rows
    assert first['reason'] == 'DIRECTION_AGAINST'
    assert second['bound']['cross'] and second['action'] == 'OPEN'
    assert second['line']['bounds']['lower'] == '99.5' and second['line']['bounds']['upper'] == '100.5'
    assert second['line']['ohlcv']['same_side'] is None
    assert morning['line']['amount']['weight'] == '3600'
    assert tomorrow['line']['amount']['weight'] == '1800' and tomorrow['bound']['cross'] is None


def test_outside_minute_range_does_not_turn_the_strict_observation_into_valid_vwap():
    inputs, events = tape()
    quote(inputs, 20, D(121 * 60))
    row = amount.derive(inputs, events)[1]
    amount.verify(row)
    line = row['line']
    assert line['excluded_minutes'] == 1 and not line['available'] and line['vwap'] is None
    assert line['amount']['available'] and row['action'] == 'OPEN'
    assert line['ohlcv']['same_side'] is None


@pytest.mark.parametrize('value,reason', [(None, 'UNUSABLE_AMOUNT'), (D('NaN'), 'UNUSABLE_AMOUNT'),
                                         (D(-3), 'UNUSABLE_AMOUNT'), (D(0), 'UNUSABLE_AMOUNT'),
                                         (D('9999999'), 'EMPTY_INTERSECTION')])
def test_bad_minute_taints_only_its_day_from_that_minute_onwards(value, reason):
    inputs, events = tape()
    first, _, _, last = amount.derive(inputs, events)
    quote(inputs, 16, value)
    early, later, am, reset = amount.derive(inputs, events)
    assert early == first and reset == last and early == amount.derive(inputs, events[:1])[0]
    for row in (later, am):
        amount.verify(row)
        state = row['line']['amount']
        assert state['reason'] == reason and not state['available']
        assert state['lower'] is state['upper'] is state['reported'] is None
        assert amount.AT(state['first_bad_at']) == OPEN + 16 * MINUTE
        assert row['action'] == 'SKIP' and row['bound']['side'] is None
    assert later['line']['previous']['amount']['available']


def test_prefix_constraints_cannot_be_erased_by_a_later_compensating_amount():
    inputs, events = tape()
    # Each cumulative amount is in the naive [80,120] x cumulative weight
    # interval but +140 in minute two cannot follow the first 80 +/- 0.5.
    quote(inputs, 1, D(80 * 60))
    quote(inputs, 2, D(140 * 60))
    quote(inputs, 3, D(80 * 60))
    row = amount.derive(inputs, events)[0]
    assert row['line']['amount']['reason'] == 'EMPTY_INTERSECTION'
    assert amount.AT(row['line']['amount']['first_bad_at']) == OPEN + 2 * MINUTE
    amount.verify(row)


def test_zero_volume_and_missing_opening_evidence():
    inputs, events = tape(zero=15)
    first, second, *rest = amount.derive(inputs, events)
    for row in (first, second, *rest):
        amount.verify(row)
    assert first['line']['amount']['reason'] == 'NO_VOLUME' and first['bound']['side'] is None
    assert second['line']['amount']['available'] and second['reason'] == 'OPENING_UNKNOWN'
    quote(inputs, 5, D(1))
    later = amount.derive(inputs, events)[1]
    assert later['line']['amount']['reason'] == 'UNUSABLE_AMOUNT'


def test_keeps_original_filters_and_does_not_deduplicate_before_a_pass():
    inputs, events = tape()
    first, second, morning, _ = events
    for e in (second, morning):
        e.update(cross_at=first['at'], kind='BREAK')
    rows = amount.derive(inputs, [first, second, morning])
    assert [x['action'] for x in rows] == ['SKIP', 'OPEN']
    second.update(reason='LOCAL_EMA', action='OBSERVE')
    rows = amount.derive(inputs, [first, second, morning])
    assert [x['action'] for x in rows] == ['SKIP', 'OBSERVE', 'OPEN']
    for row in rows:
        amount.verify(row)


def test_opening_chase_waits_for_stability_and_limits_to_one_lot():
    inputs, events = tape()
    for n in range(1, 16):
        quote(inputs, n, D(95 * 60))
    packet = inputs[0][0][1]
    at = OPEN + 15 * MINUTE
    mark = inputs[3][KEY, at]
    # Zero volume leaves the prior average unchanged, so the slope is against a chase.
    packet.minutes[at] = replace(packet.minutes[at], turnover=D(0), volume=0)
    bar = replace(mark.execution.bar, volume=D(0))
    inputs[3][KEY, at] = replace(mark, execution=replace(mark.execution, bar=bar))
    first, second, *_ = amount.derive(inputs, events)
    assert first['reason'] == second['reason'] == 'WAIT_STABLE'
    assert first['bound']['chase']
    for n in range(16, 31):
        quote(inputs, n, D(110 * 60))
    # Strict 1% stability requires the entire interval, and the price must be above its upper bound.
    quote(inputs, 30, D('102.21') * 60)  # conditional mean interval 101.99 to 102.99
    second = amount.derive(inputs, events)[1]
    assert second['bound']['stable'] and second['action'] == 'OPEN' and second['light']
    amount.verify(second)
    second['light'] = False
    with pytest.raises(ValueError, match='AMOUNT_GATE'):
        amount.verify(second)


@pytest.mark.parametrize('fault', ['tick', 'time', 'rank', 'multiplier', 'amount', 'price'])
def test_physical_join_and_readback_fail_closed(fault):
    inputs, events = tape()
    at = OPEN + 3 * MINUTE
    marks = inputs[3]
    mark = marks[KEY, at]
    if fault in ('amount', 'price'):
        row = amount.derive(inputs, events)[1]
        if fault == 'amount':
            row['line']['amount']['reported'] = '99999999'
        else:
            row['line']['bounds']['upper'] = '2'
        with pytest.raises(ValueError, match='AMOUNT'):
            amount.verify(row)
        return
    if fault == 'time':
        marks[KEY, at] = replace(mark, received_at=at + MINUTE)
    elif fault == 'rank':
        marks[KEY, at] = replace(mark, active_rank1=False)
    else:
        altered = dict(tick_size=D(1)) if fault == 'tick' else dict(multiplier=D(10))
        facts = replace(mark.execution.facts, **altered)
        marks[KEY, at] = replace(mark, execution=replace(mark.execution, facts=facts))
    with pytest.raises(ValueError, match='AMOUNT_TICK|RELEARN_VWAP'):
        amount.derive(inputs, events)
