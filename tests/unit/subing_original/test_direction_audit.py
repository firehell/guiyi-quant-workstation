"""Direction is tied to one physical signal close, including delayed confirmation and top-ups."""
from datetime import datetime, timedelta

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_direction_audit as audit

START = datetime.fromisoformat('2025-01-03T09:30:00+08:00')
NEXT = START + timedelta(minutes=15)
ADD = NEXT + timedelta(minutes=15)
CONTRACT = 'JM2505'


def _bar(at, close, ema):
    return dict(bar_end=at.isoformat(), confirmed_at=(at + timedelta(seconds=1)).isoformat(),
                trading_day='2025-01-03', phase='OWNED', epoch='a', quality='VERIFIED', factor_ready=True,
                completed=True, source='bar-' + at.isoformat(), close=str(close), ema=str(ema), dif='1', dea='0')


def _tape():
    a, b = _bar(START - timedelta(minutes=15), 105, 102), _bar(START, 99, 101)
    c, d = _bar(NEXT, 105, 102), _bar(ADD, 107, 103)
    bars = {(CONTRACT, '15m', at): pair for at, pair in ((START, (a, b)), (NEXT, (b, c)), (ADD, (c, d)))}
    seed = dict(contract=CONTRACT, frequency='15m', side='LONG', at=b['bar_end'], source=b['source'],
                cross_at=b['bar_end'], kind='CROSS', age=0, aligned=False, near='NEAR', action='OBSERVE',
                reason='RANGE', trading_day=b['trading_day'], structure=dict(source=b['source'], trend='LONG'),
                impulse=False, scale='proof')
    event = dict(seed, at=c['bar_end'], source=c['source'], structure=dict(source=c['source'], trend='LONG'),
                 kind='BREAK', age=1, aligned=True, action='OPEN', reason='PASS')
    filters = [seed, event]
    app, = audit.report.signals.schedule(filters, 'daily').values()
    return dict(filters=filters, applications=[dict(app, status='QUEUED')]), bars, {(CONTRACT, '15m', START, 'LONG'): b}


def _attempt(at, decision, price, ref, uid, adding=None):
    available = (at + timedelta(seconds=2)).isoformat()
    order, receipt = [(at + timedelta(minutes=i)).isoformat() for i in (1, 2)]
    common = dict(role='OPEN', signal_id='signal-' + uid, signal_bar_end=at.isoformat(),
                  signal_available_at=available, contract=CONTRACT, origin=at.isoformat())
    identity = dict(side='BUY', direction='LONG', position_effect='OPEN', native_order_at=order,
                    native_order_id='order-' + uid, quantity=1)
    child = dict(identity, candidate_open_at=order, candidate_bar_end=receipt, filled=1, status='FILLED')
    attempt = dict(common, decision=decision, orders=[child], order_reference_price=ref, add_to=adding)
    fill = dict(common, **identity, native_trade_id=uid, modeled_fill_at=order, native_fill_at=receipt,
                positions_before={CONTRACT: 1} if adding else {}, positions_after={CONTRACT: 2 if adding else 1},
                trading_day='2025-01-03', price=price)
    return attempt, fill


def _account():
    body, bars, crosses = _tape()
    app = {k: v for k, v in body['applications'][0].items() if k != 'status'}
    parent = 'run:' + digest([app, app['source']])
    next_source = bars[CONTRACT, '15m', ADD][1]['source']
    child = 'run:' + digest([audit.VERSION, 'ADD', parent, next_source, app['source']])
    first, fill = _attempt(NEXT, parent, '101', '105', 'a')
    add, second = _attempt(ADD, child, '106', '107', 'b', parent)
    body.update(attempts=[first, add], native_fills=[fill, second], management=[
        dict(contract=CONTRACT, frequency='15m', at=ADD.isoformat(), status='HOLD', handover=None,
             side='LONG', quantity=1)])
    stats = dict(run_id='run', additions=1, rounds=[dict(entry_ids=['a', 'b'])])
    return body, bars, crosses, stats


def test_opposite_watch_can_confirm_then_fill_across_ema_and_add_on_its_own_bar():
    body, bars, crosses, stats = _account()
    counts = audit._summary()
    initial, queued = audit._events(body, bars, crosses, counts)
    audit._entries(body, stats, bars, initial, queued, counts, {'a': {'round_net': '-5'}})
    assert counts['wrong_cross_observed'] == counts['wrong_then_filled'] == 1
    assert counts['selected_break'] == counts['initial_break'] == 1
    assert counts['initial_signal']['ALIGNED'] == counts['initial_fill']['OPPOSITE'] == 1
    assert counts['add_signal']['ALIGNED'] == counts['add_fill']['ALIGNED'] == 1
    example, = counts['examples']
    assert (example['ema'], example['close'], example['price'], example['round_net']) == ('102', '105', '101', '-5')


@pytest.mark.parametrize('error', ('age', 'direction', 'missing', 'seed', 'stale', 'clock', 'source'))
def test_broken_observation_chain_cannot_count_as_an_entry(error):
    body, bars, crosses = _tape()
    seed, follow = body['filters']
    current = bars[CONTRACT, '15m', NEXT][1]
    if error == 'age':
        follow['age'] = 2
    elif error == 'direction':
        current['dif'] = '0'
    elif error == 'missing':
        body['filters'].pop()
        body['applications'].clear()
    elif error == 'seed':
        follow['cross_at'] = NEXT.isoformat()
    elif error == 'stale':
        seed['action'] = 'SKIP'
    elif error == 'clock':
        current['confirmed_at'] = (NEXT + timedelta(seconds=3)).isoformat()
    else:
        follow['source'] = 'other'
    with pytest.raises(ValueError, match='DIRECTION_'):
        audit._events(body, bars, crosses, audit._summary())


def test_equal_dif_dea_ends_the_observation_and_a_touch_stays_separate():
    body, bars, crosses = _tape()
    body['filters'].pop()
    body['applications'].clear()
    bars[CONTRACT, '15m', NEXT][1]['dif'] = '0'
    bars[CONTRACT, '15m', START][1]['close'] = '101'
    counts = audit._summary()
    audit._events(body, bars, crosses, counts)
    assert counts['cross']['ON_LINE'] == counts['observe']['ON_LINE'] == 1
    assert sum(counts['break'].values()) == 0


def test_break_cannot_skip_a_still_valid_intermediate_observation():
    body, bars, crosses = _tape()
    event = body['filters'][1]
    bar = bars[CONTRACT, '15m', ADD][1]
    event.update(at=ADD.isoformat(), source=bar['source'], age=2)
    event['structure']['source'] = bar['source']
    with pytest.raises(ValueError, match='DIRECTION_BREAK'):
        audit._events(body, bars, crosses, audit._summary())


@pytest.mark.parametrize('error', ('add_basis', 'period', 'side', 'receipt', 'quantity'))
def test_opening_and_addition_are_bound_to_native_ledger_and_local_clock(error):
    body, bars, crosses, stats = _account()
    counts = audit._summary()
    initial, queued = audit._events(body, bars, crosses, counts)
    if error == 'add_basis':
        body['attempts'][1]['decision'] = 'other'
    elif error == 'period':
        body['management'][0]['frequency'] = '30m'
    elif error == 'side':
        body['native_fills'][0]['direction'] = 'SHORT'
    elif error == 'quantity':
        body['native_fills'][0]['quantity'] = 2
    else:
        body['native_fills'][1]['native_fill_at'] = ADD.isoformat()
    with pytest.raises(ValueError, match='DIRECTION_'):
        audit._entries(body, stats, bars, initial, queued, counts, {'a': {}})


def test_round_outcome_uses_all_fees_and_keeps_marked_positions_open():
    first = dict(contract=CONTRACT, direction='LONG', status='CLOSED', quantity=1, native_entry_id='a',
                 fees='2', net_pnl='-3')
    second = dict(first, native_entry_id='b', status='OPEN', net_pnl=None, unrealized_pnl='8')
    row = dict(entry_ids=['a', 'b'], contract=CONTRACT, side='LONG', net='3', open_qty=1, total_quantity=2,
               closed=False)
    rounds = audit._rounds([first, second], dict(rounds=[row]))
    assert rounds['a'] == rounds['b'] == dict(round_closed=False, round_outcome='OPEN', round_net='3', round_fees='4')
    with pytest.raises(ValueError, match='DIRECTION_ROUND'):
        audit._rounds([first, second], dict(rounds=[dict(row, net='5')]))
