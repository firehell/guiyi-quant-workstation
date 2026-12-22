"""Native synthetic minutes only. No files, research dispatch or account activity."""
from copy import deepcopy
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D, localcontext
import json
from types import SimpleNamespace as NS

import pytest

from app.backtest_center.codec import digest
from app.backtest_center.plus_inputs import MINUTE, InputSlice, Minute, Session
from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
from guiyi_quant.subing_original.account import ExecutionMinute
from scripts.research.subing_relearn_vwap import observe

KEY = 'JM2609'
DAY = date(2026, 5, 11)
OPEN = datetime.fromisoformat('2026-05-08T21:00:00+08:00')
DAY_OPEN = datetime.fromisoformat('2026-05-11T09:00:00+08:00')


def sample(side='LONG', zero=0):
    def quote(value):
        return D(value if side == 'LONG' else 200 - value)

    windows = (Session(DAY, OPEN, OPEN + 30 * MINUTE), Session(DAY, DAY_OPEN, DAY_OPEN + 15 * MINUTE),
               Session(DAY + timedelta(days=1), DAY_OPEN + timedelta(days=1), DAY_OPEN + timedelta(days=1, minutes=15)))
    cfg, costs = NS(contract=KEY, product='jm'), NS(contract=KEY, rows_sha256='costs')
    packet = InputSlice(None, (), (), (), {}, {}, windows, 'test', 'slice', {}, {})
    minutes, events, rank = {}, [], []
    part = NS(product='jm', contract=KEY, data={}, ends={})
    for session in windows:
        day = session.day
        start = OPEN if day == DAY else session.start
        stop = windows[1].end if day == DAY else session.end
        if session.start == start:
            rank.append(dict(contract=KEY, trading_day=str(day), first_session_open=start.isoformat()))
        identity = digest([packet.slice_hash, costs.rows_sha256, str(day)])
        fees = FeeSchedule(*([D(0)] * 6), source_id=identity)
        facts = ExecutionFacts(KEY, day, D('0.5'), D(60), D(100), D('0.1'), D('0.1'), D(140), D(60), fees, identity)
        for i, end in enumerate(session.minute_ends(), 1):
            at = end.astimezone(timezone.utc)
            volume = 0 if end <= OPEN + zero * MINUTE else 1 if session.start == OPEN else 2
            price = 100 if i < 15 else 115 if i == 15 else 99
            if session.start != OPEN:
                price = 102 if day == DAY else 110
            close = quote(99 if i == 15 and session.start == OPEN else 103)
            values = D(100), D(120), D(80), close
            packet.minutes[at] = Minute(end, session, *values, volume, quote(price) * volume * 60, 42)
            bar = StrategyBar('jm', KEY, '1m', at, day, *values, D(volume), D(42), 'slice:' + at.isoformat(),
                              at, session_open_at=session.start, session_close_at=stop)
            minutes[KEY, at] = ExecutionMinute(ExecutionBar(bar, facts), at, start, True, 1, 50)
            for freq in ('5m', '15m', '30m', '60m'):
                if i % int(freq[:-1]) and end != session.end:
                    continue
                point = dict(bar_end=at.isoformat(), trading_day=str(day), close=str(close), phase='OWNED',
                             confirmed_at=(at + timedelta(microseconds=1)).isoformat(), completed=True,
                             quality='VERIFIED', source=f'{freq}-{at}')
                part.data.setdefault(freq, []).append(point)
                part.ends.setdefault(freq, []).append(at)
                if freq == '15m':
                    events.append(event(point, side, freq))
    return ([(cfg, packet, costs)], [], rank, minutes, {KEY: part}), events


def event(point, side, freq):
    return dict(contract=KEY, at=point['bar_end'], trading_day=point['trading_day'], frequency=freq,
                source=point['source'], facts=dict(close=point['close']), side=side)


@pytest.mark.parametrize('side,first,late,reset', [('LONG', '101', '101', '110'), ('SHORT', '99', '99', '90')])
def test_signed_deviation_cross_and_exchange_day_reset(side, first, late, reset):
    inputs, events = sample(side)
    old = deepcopy((inputs, events))
    rows = observe(inputs, events)
    assert (inputs, events) == old and json.loads(json.dumps(rows)) == rows
    initial, second, morning, tomorrow = rows
    assert initial['vwap'] == first and initial['available'] and not initial['same_side']
    assert initial['previous'] is initial['cross'] is None
    assert initial['opening']['vwap_aligned'] and initial['opening']['previous_vwap'] == '100'
    assert D(initial['opening']['vwap_change']) == (1 if side == 'LONG' else -1)
    assert initial['opening'] == morning['opening'] == second['opening']
    assert second['weight'] == '1800' and second['turnover'] == '180000' and second['multiplier'] == '60'
    assert second['previous']['vwap'] == first and second['vwap'] == '100' and second['cross']
    assert D(second['deviation']) == D('0.03' if side == 'LONG' else '-0.03')
    assert morning['vwap'] == late and morning['minutes'] == 45 and morning['weight'] == '3600'
    assert morning['previous']['at'] == second['at'] and not morning['cross']
    assert tomorrow['vwap'] == reset and tomorrow['previous'] is None and tomorrow['opening']['minutes'] == 15
    assert tomorrow['opening']['vwap_aligned'] is False
    assert observe(inputs, list(reversed(events))) == list(reversed(rows))


def test_no_future_minutes_and_no_opening_snapshot_before_minute_fifteen():
    inputs, events = sample()
    early = event(inputs[-1][KEY].data['5m'][0], 'LONG', '5m')
    early_row, first, *_ = observe(inputs, [early, *events])
    assert early_row['opening'] is None and early_row['minutes'] == 5
    packet = inputs[0][0][1]
    del packet.minutes[OPEN + 16 * MINUTE]
    assert observe(inputs, [early, events[0]]) == [early_row, first]
    del packet.minutes[OPEN + 6 * MINUTE]
    assert observe(inputs, [early]) == [early_row]
    assert observe(inputs, []) == []


@pytest.mark.parametrize('freq', ['30m', '60m'])
def test_previous_is_same_frequency_including_short_session_tail(freq):
    inputs, events = sample()
    part = inputs[-1][KEY]
    pair = [event(row, 'LONG', freq) for row in part.data[freq][:2]]
    first, other, second = observe(inputs, [pair[0], events[1], pair[1]])
    assert first['previous'] is None and other['previous']['minutes'] == 15
    assert first['prefix_sha256'] == other['prefix_sha256']
    assert second['previous']['at'] == first['at'] and second['previous']['source'] == pair[0]['source']


def test_strict_break_from_touch_but_no_break_on_a_touch():
    inputs, events = sample()
    packet = inputs[0][0][1]
    mark = OPEN + 15 * MINUTE
    packet.minutes[mark] = replace(packet.minutes[mark], turnover=D(85 * 60))
    first, second, *_ = observe(inputs, events)
    assert D(first['deviation']) == 0 and first['same_side'] is False and second['cross'] is True
    inputs, events = sample()
    packet = inputs[0][0][1]
    for i in range(16, 31):
        mark = OPEN + i * MINUTE
        packet.minutes[mark] = replace(packet.minutes[mark], turnover=D(105 * 60))
    second = observe(inputs, events)[1]
    assert second['same_side'] is False and second['cross'] is False and D(second['deviation']) == 0


def test_zero_volume_is_not_an_amount_gap_and_needs_a_positive_denominator():
    inputs, events = sample(zero=15)
    first, second, *_ = observe(inputs, events)
    assert first['reason'] == 'NO_VOLUME' and first['excluded_minutes'] == 0
    assert first['opening']['vwap_aligned'] is first['same_side'] is first['vwap'] is first['deviation'] is None
    assert second['available'] and second['vwap'] == '99' and second['cross'] is None
    inputs, events = sample(zero=14)
    opening = observe(inputs, events)[0]['opening']
    assert opening['vwap'] == '115' and opening['vwap_change'] is opening['vwap_aligned'] is None


@pytest.mark.parametrize('amount', [D(0), D(4799), D(7201), D('NaN'), None])
def test_invalid_amount_taints_only_subsequent_prefixes_of_same_session_day(amount):
    inputs, events = sample()
    first, _, _, tomorrow = observe(inputs, events)
    packet, at = inputs[0][0][1], OPEN + 16 * MINUTE
    packet.minutes[at] = replace(packet.minutes[at], turnover=amount)
    earlier, second, later, reset = observe(inputs, events)
    assert first == earlier and reset == tomorrow and later['opening'] == earlier['opening']
    assert second['previous']['vwap'] == first['vwap'] and second['reason'] == 'TURNOVER_GAP'
    assert later['excluded_minutes'] == 1 and not later['available']
    assert later['vwap'] is later['same_side'] is later['cross'] is later['deviation'] is None


def test_positive_amount_on_zero_volume_and_compensated_turnover_changes():
    inputs, events = sample(zero=1)
    packet, at = inputs[0][0][1], OPEN + MINUTE
    packet.minutes[at] = replace(packet.minutes[at], turnover=D('0.1'))
    assert observe(inputs, events)[0]['reason'] == 'TURNOVER_GAP'
    inputs, events = sample()
    packet = inputs[0][0][1]
    before = observe(inputs, events)[0]
    packet.minutes[at] = replace(packet.minutes[at], turnover=D(4800))
    packet.minutes[at + MINUTE] = replace(packet.minutes[at + MINUTE], turnover=D(7200))
    with localcontext() as ctx:
        ctx.prec = 6
        after = observe(inputs, events)[0]
    assert before['vwap'] == after['vwap'] and before['deviation'] == after['deviation']
    assert before['prefix_sha256'] != after['prefix_sha256']


@pytest.mark.parametrize('bad', ['missing', 'missing_native', 'rank', 'received', 'late_terms', 'native_volume',
                                 'native_at', 'multiplier', 'source', 'facts', 'rank_day', 'opening', 'costs'])
def test_missing_or_mismatched_non_signal_minute_is_rejected(bad):
    inputs, events = sample()
    (_, packet, costs), = inputs[0]
    rank, minutes = inputs[2:4]
    at = OPEN + 3 * MINUTE
    mark, native = minutes[KEY, at], packet.minutes[at]
    if bad == 'missing':
        del minutes[KEY, at]
    elif bad == 'missing_native':
        del packet.minutes[at]
    elif bad == 'rank':
        minutes[KEY, at] = replace(mark, active_rank1=False)
    elif bad == 'received':
        minutes[KEY, at] = replace(mark, received_at=at + MINUTE)
    elif bad == 'late_terms':
        minutes[KEY, at] = replace(mark, facts_known_at=at)
    elif bad == 'native_volume':
        packet.minutes[at] = replace(native, volume=9)
    elif bad == 'native_at':
        packet.minutes[at] = replace(native, end=at + MINUTE)
    elif bad in ('multiplier', 'facts'):
        change = dict(multiplier=D(20)) if bad == 'multiplier' else dict(source_id='wrong')
        facts = replace(mark.execution.facts, **change)
        minutes[KEY, at] = replace(mark, execution=replace(mark.execution, facts=facts))
    elif bad == 'source':
        bar = replace(mark.execution.bar, source_identity='other')
        minutes[KEY, at] = replace(mark, execution=replace(mark.execution, bar=bar))
    elif bad == 'rank_day':
        rank[0]['contract'] = 'JM2701'
    elif bad == 'opening':
        rank[0]['first_session_open'] = DAY_OPEN.isoformat()
    else:
        costs.rows_sha256 = 'other'
    with pytest.raises(ValueError, match='RELEARN_VWAP'):
        observe(inputs, events)


@pytest.mark.parametrize('bad', ['source', 'side', 'close', 'late', 'naive', 'unowned', 'missing_previous', 'unknown_period'])
def test_signal_requires_matching_completed_physical_bars(bad):
    inputs, events = sample()
    part = inputs[-1][KEY]
    current = events[1]
    if bad in ('source', 'side'):
        current[bad] = 'other'
    elif bad == 'close':
        current['facts']['close'] = '20'
    elif bad == 'late':
        part.data['15m'][0]['confirmed_at'] = current['at']
    elif bad == 'naive':
        current['at'] = current['at'][:19]
    elif bad == 'unowned':
        part.data['15m'][0]['phase'] = 'NON_DOMINANT'
    elif bad == 'missing_previous':
        del part.data['15m'][0], part.ends['15m'][0]
    else:
        current['frequency'] = '1d'
    with pytest.raises(ValueError, match='RELEARN_VWAP'):
        observe(inputs, [current])
