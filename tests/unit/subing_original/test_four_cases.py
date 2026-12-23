"""Receipt attribution fixtures only. They do not run an account or simulate PnL."""
from copy import deepcopy

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_four_cases as cases

AT = '2026-05-06T10:00:00+08:00'
AVAILABLE = '2026-05-06T10:00:02+08:00'
ORDER = '2026-05-06T10:01:00+08:00'
FILL = '2026-05-06T10:02:00+08:00'
EARLY = '2026-05-06T09:30:00+08:00'
DAY, KEY = '2026-05-06', 'JM2609'


def sample(status='QUEUED'):
    bar = dict(bar_end=AT, close='105', ema='100')
    source = dict(contract=KEY, frequency='30m', at=AT, side='LONG')
    card = dict(source, case='D00', candles=[bar], trading_day=DAY)
    model = dict(case='D00', source='prefix', card_sha256=digest(card))
    data = [dict(card=card, model=model, owner=dict(case='D00', geometry='FAR', action='OPEN'))]
    shared = dict(source, light=True, source='prefix', cross_at=AT, kind='CROSS')
    facts = dict(ema='100', close='105', local='ALIGNED', upper={'1d': dict(against=False)})
    signal = dict(shared, facts=facts, structure={'source': 'prefix'}, trading_day=DAY, action='OPEN',
                  near='FAR', path='FAR', reason='PASS')
    app = dict(shared, day=DAY, ema='100', counter=False)
    snap = dict(window='forward', product='jm', arm='probe', ticks=1, filters=digest([signal]),
                selected=digest([app]))
    uid = digest(snap)
    body = dict(filters=[signal], applications=[dict(app, status=status)], attempts=[], native_fills=[])
    record = dict(run_id=uid, snapshot=snap, result=dict(report=body))
    stats = dict(run_id=uid, rounds=[])
    if status == 'QUEUED':
        basis = dict(source='prefix', ema='100', known_at=AVAILABLE)
        proof = uid + ':' + digest([app, 'prefix'])
        core = dict(role='OPEN', origin=AT, signal_bar_end=AT, signal_available_at=AVAILABLE,
                    signal_id='signal', contract=KEY)
        order = dict(direction='LONG', position_effect='OPEN', side='BUY', native_order_id='o', native_order_at=ORDER)
        child = dict(order, quantity=1, filled=1, candidate_open_at=ORDER, candidate_bar_end=FILL)
        body['attempts'] = [dict(core, decision=proof, confirmed_basis=basis, order_reference_price='105', orders=[child])]
        body['native_fills'] = [dict(core, **order, native_fill_at=FILL, modeled_fill_at=ORDER, price='106',
                                     quantity=1, native_trade_id='f', positions_before={}, positions_after={KEY: 1})]
        stats['rounds'] = [dict(contract=KEY, side='LONG', signal_at=AT, entry_id='f', frequency='30m')]
    return data, record, stats, body


def read(data, record, stats):
    row, = cases.match(data, 'probe', 1, record, stats)
    return row


def test_first_open_requires_own_native_order_and_receipt():
    data, record, stats, body = sample()
    row = read(data, record, stats)
    assert row['selected'] and row['ordered'] and row['filled'] and row['counter'] is False
    assert row['fill_at'] == FILL and row['modeled_fill_at'] == row['order_at'] == ORDER
    assert row['quantity'] == 1 and row['price'] == '106' and row['position'] == 'FLAT'
    assert row['source'] == 'prefix' and row['run_id'] == stats['run_id'] and row['path'] == 'FAR'
    child = body['attempts'][0]['orders'][0]
    child.update(filled=0, candidate_guard='EMA_CROSSED_BEFORE_EXECUTION')
    body['native_fills'].clear()
    stats['rounds'].clear()
    row = read(data, record, stats)
    assert row['ordered'] and not row['filled'] and row['unfilled'] == child['candidate_guard']
    assert row['price'] is row['fill_at'] is None


@pytest.mark.parametrize('side,position,sign', [('LONG', 'SAME', 1), ('SHORT', 'OPPOSITE', -1)])
def test_occupied_after_reduction_has_no_new_entry(side, position, sign):
    status = 'SAME_CLOCK_CHANGE_OR_OCCUPIED'
    data, record, stats, body = sample(status)
    initial = dict(contract=KEY, direction=side, native_fill_at='2026-05-06T09:32:00+08:00', signal_bar_end=EARLY,
                   native_trade_id='old', quantity=2, price='104', position_effect='OPEN',
                   positions_before={}, positions_after={KEY: sign * 2})
    reduced = dict(initial, native_fill_at=AT, position_effect='CLOSE', positions_before={KEY: sign * 2},
                   positions_after={KEY: sign}, native_trade_id='exit', quantity=1)
    body['native_fills'] = [initial, reduced]
    stats['rounds'] = [dict(contract=KEY, side=side, signal_at=EARLY, entry_id='old', frequency='15m')]
    row = read(data, record, stats)
    assert row['selected'] and row['same_clock_fill'] and row['position'] == position
    assert row['held_qty'] == 1 and row['held_entry']['frequency'] == '15m' and row['held_entry']['quantity'] == 2
    assert row['unfilled'] == status and not row['ordered'] and not row['filled']
    reduced['native_fill_at'] = '2026-05-06T09:47:00+08:00'
    assert not read(data, record, stats)['same_clock_fill']


@pytest.mark.parametrize('when,freq', [(AT, '60m'), (FILL, '30m')])
def test_larger_period_and_later_break_cannot_claim_cross(when, freq):
    data, record, stats, body = sample()
    app = body['applications'][0]
    app.update(frequency=freq, at=when, kind='BREAK' if when != AT else 'CROSS', source='other')
    stats['rounds'][0].update(frequency=freq, signal_at=when)
    body['attempts'][0]['signal_bar_end'] = when
    record['snapshot']['selected'] = digest([{k: v for k, v in app.items() if k != 'status'}])
    record['run_id'] = stats['run_id'] = digest(record['snapshot'])
    row = read(data, record, stats)
    assert not row['selected'] and not row['ordered'] and not row['filled']
    assert row['unfilled'] == 'NOT_SELECTED'


@pytest.mark.parametrize('failure', ['basis', 'card', 'source', 'add', 'order', 'round', 'duplicate', 'receipt'])
def test_inconsistent_join_is_rejected(failure):
    data, record, stats, body = sample()
    attempt = body['attempts'][0]
    if failure == 'basis':
        attempt['confirmed_basis']['source'] = 'elsewhere'
    elif failure == 'card':
        data[0]['card']['contract'] = 'JM2610'
    elif failure == 'source':
        data[0]['model']['source'] = 'elsewhere'
    elif failure == 'add':
        attempt['add_to'] = 'old'
    elif failure == 'order':
        attempt['orders'][0]['candidate_open_at'] = AVAILABLE
    elif failure == 'round':
        stats['rounds'][0]['entry_id'] = 'other'
    elif failure == 'duplicate':
        body['attempts'].append(deepcopy(attempt))
    else:
        body['native_fills'][0]['native_fill_at'] = ORDER
    with pytest.raises(ValueError, match='SUBING_COURSE_'):
        read(data, record, stats)
