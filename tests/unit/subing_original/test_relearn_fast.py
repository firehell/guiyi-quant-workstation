"""Session-bounded, same-contract five-minute evidence on controlled native minutes."""
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
import json
from types import SimpleNamespace as NS

import pytest

from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY
from app.backtest_center.plus_inputs import MINUTE, Minute, Session
from guiyi_quant.subing_inputs import StrategyBar
from scripts.research.subing_relearn_fast import observe

KEY, OTHER = 'JM2609', 'JM2701'
START = datetime.fromisoformat('2026-05-11T09:00:00+08:00')
AT = datetime.fromisoformat


def sample(days=((KEY, (63, 50)),), *, side='LONG', prices=None):
    packets, rank, marks, events = {}, [], {}, []
    serial = 0
    for d, (key, durations) in enumerate(days):
        start = START + timedelta(days=d)
        day = start.date()
        rank.append(dict(trading_day=str(day), contract=key, first_session_open=start.isoformat()))
        packet = packets.setdefault(key, NS(slice_hash='physical-' + key, minutes={}, sessions=[]))
        for duration in durations:
            window = Session(day, start, start + duration * MINUTE)
            packet.sessions.append(window)
            for i, end in enumerate(window.minute_ends()):
                if not i % 5:
                    serial += 1
                value = 100 + serial if side == 'LONG' else 200 - serial
                close = D(prices[serial-1] if prices else value)
                at = end.astimezone(timezone.utc)
                packet.minutes[at] = Minute(end, window, close, close, close, close, 1, close * 60, 1000)
                bar = StrategyBar('jm', key, '1m', at, day, close, close, close, close, D(1), D(1000),
                                  packet.slice_hash + ':' + at.isoformat(), at, session_open_at=start,
                                  session_close_at=window.end)
                marks[key, at] = NS(active_rank1=True, received_at=at, execution=NS(bar=bar))
            events.append(dict(contract=key, frequency='15m', side=side, trading_day=str(day),
                               at=window.end.isoformat()))
            start = window.end + 30 * MINUTE
    specs = [(NS(contract=k, product='jm'), p, None) for k, p in packets.items()]
    return (specs, [], rank, marks, {}), events


@pytest.mark.parametrize(('side', 'prior', 'current', 'close'), [
    ('LONG', '111', '112', '122'), ('SHORT', '189', '188', '178')])
def test_exact_sma_pair_includes_legal_short_tail_and_omits_same_clock(side, prior, current, close):
    inputs, events = sample(side=side)
    rows = observe(inputs, events)
    assert json.loads(json.dumps(rows)) == rows
    early, row = rows
    assert not early['available'] and early['reason'] == 'WARMUP' and early['aligned'] is None
    assert row['available'] and row['aligned'] and row['bars'] == 22
    assert (row['previous_sma21'], row['sma21'], row['close']) == (prior, current, close)
    assert len(row['source']) == 64 and AT(row['start']) == START + 5 * MINUTE
    assert AT(row['end']) == AT(events[1]['at']) - 5 * MINUTE
    assert AT(row['known_at']) == AT(row['end']) + INTRADAY_AVAILABILITY < AT(events[1]['at'])
    assert observe(inputs, events[::-1]) == rows[::-1]
    assert observe(inputs, [dict(events[1], frequency='60m'), *events]) == [None, *rows]


@pytest.mark.parametrize(('prices', 'same', 'slope'), [
    ([100] * 23, False, False),
    ([100] + [99] * 20 + [100, 200], True, False),
    ([99] + [101] * 20 + [100, 200], False, True)])
def test_price_and_slope_are_both_strict(prices, same, slope):
    inputs, events = sample(prices=prices)
    row = observe(inputs, events)[-1]
    assert row['available'] and row['same_side'] is same and row['slope_aligned'] is slope
    assert not row['aligned']


def test_need_22_completed_ends_and_only_join_same_uninterrupted_rank_one_contract():
    inputs, events = sample(((KEY, (100,)), (KEY, (15,))))
    row = observe(inputs, events)[-1]
    assert row['available'] and AT(row['start']) == START + 5 * MINUTE
    inputs, events = sample(((KEY, (110,)), (OTHER, (15,)), (KEY, (15,))))
    rows = observe(inputs, events)
    assert [r['bars'] for r in rows] == [21, 2, 2]
    assert all(not r['available'] and r['reason'] == 'WARMUP' for r in rows)


def test_prefix_can_supply_one_early_leg_without_current_or_later_minutes():
    inputs, events = sample(((OTHER, (60,)), (KEY, (115,)), (KEY, (30,)), (OTHER, (45,))))
    result = observe(inputs, events)[1]
    cutoff = AT(events[1]['at']) - 5 * MINUTE
    marks = {k: v for k, v in inputs[3].items() if k[0] == KEY and k[1] <= cutoff}
    prefix = (*inputs[:3], marks, inputs[-1])
    assert observe(prefix, [events[1]]) == [result]
    packet = inputs[0][1][1]
    for stamp in tuple(packet.minutes):
        if stamp > cutoff:
            del packet.minutes[stamp]
    assert observe(prefix, [events[1]]) == [result] and result['available']
    assert observe(prefix, []) == []


@pytest.mark.parametrize('gap', ['native', 'mark', 'interior', 'session', 'late', 'rank', 'identity', 'price'])
def test_unverified_bucket_cannot_be_skipped_in_favor_of_an_older_one(gap):
    inputs, events = sample(((KEY, (135,)),))
    packet, marks = inputs[0][0][1], inputs[3]
    at = START + (129 if gap == 'interior' else 130) * MINUTE
    mark = marks[KEY, at]
    if gap == 'native':
        del packet.minutes[at]
    elif gap in ('mark', 'interior'):
        del marks[KEY, at]
    elif gap == 'session':
        packet.minutes[at] = replace(packet.minutes[at], session=Session(START.date(), START, at))
    elif gap == 'late':
        mark.received_at += MINUTE
    elif gap == 'rank':
        mark.active_rank1 = False
    elif gap == 'identity':
        mark.execution.bar = replace(mark.execution.bar, source_identity='other')
    elif gap == 'price':
        packet.minutes[at] = replace(packet.minutes[at], close=D(1))
    row, = observe(inputs, events)
    assert not row['available'] and row['aligned'] is None and row['reason'] == 'MINUTE_UNVERIFIED'
    assert AT(row['failed_end']) == START + 130 * MINUTE


def test_signal_must_have_a_dated_owner_and_a_valid_15m_session_endpoint():
    inputs, events = sample()
    with pytest.raises(ValueError, match='FAST_EVENT'):
        observe(inputs, [dict(events[0], contract=OTHER)])
    with pytest.raises(ValueError, match='FAST_ENDPOINT'):
        observe(inputs, [dict(events[0], at=(START + 5 * MINUTE).isoformat())])
