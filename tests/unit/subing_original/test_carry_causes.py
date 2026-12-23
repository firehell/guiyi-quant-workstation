"""Synthetic order/fill receipts and marks. No matching engine, reports or answer sheets."""
from copy import deepcopy
from datetime import timedelta
import json

import pytest

from scripts.research import subing_carry_causes as causes
from tests.unit.subing_original.test_launch_outcomes import PAIR, START, sample


def clock(minutes):
    return (START + timedelta(minutes=minutes)).isoformat()


def account(side='LONG', *, path='TREND', start=2, end=50, entry='104', changes=(), delay=0, net='-5.23'):
    bars, record, stats, points, event = sample(side, net=net, closed=end is not None, delay=delay, count=9)
    event.update(path=path)
    body = record['result']['report']
    body.update(native_fills=[], attempts=[], management=[], applications=[dict(event, status='QUEUED', counter=False)])
    receipt = stats['rounds'][0]
    receipt.update(entry_id='t0', entry_ids=[], entry_at=clock(start - 1), open_qty=int(end is None))
    size = 0
    sequence = [(start, 'OPEN', entry), *changes]
    if end is not None:
        sequence.append((end, 'CLEAR', '102'))
    for i, (at, role, price) in enumerate(sequence):
        qty = size if role == 'CLEAR' else 1
        size += qty if role == 'OPEN' else -qty
        key = f't{i}'
        if role == 'OPEN':
            receipt['entry_ids'].append(key)
        shared = dict(contract=PAIR[0], role=role, signal_id=key,
                      signal_bar_end=clock(at - 2) if i else event['at'])
        child = dict(native_order_id=key, filled=qty, quantity=qty, status='FILLED')
        reasons = dict(OPEN=[], REDUCE=['PREVIOUS_EXTREME'], CLEAR=['TRAILING_CLOSE', 'STOP'])
        body['attempts'].append(dict(shared, orders=[child], reasons=reasons[role]))
        body['native_fills'].append(dict(shared, native_order_id=key, native_trade_id=key, direction=side,
                                         fee='1', price=price, quantity=qty, position_effect='OPEN' if role == 'OPEN' else 'CLOSE',
                                         native_fill_at=clock(at), modeled_fill_at=clock(at - 1),
                                         positions_after={PAIR[0]: size if side == 'LONG' else -size} if size else {}))
    return bars, record, stats, points, body


def measure(*args, **kwargs):
    return causes.measure(*account(*args, **kwargs)[:3])


def test_pool_exact_settled_positive_negative_and_zero_sums_by_path():
    loss = measure()
    win = measure(path='TACTICAL', net='4.00000001')
    flat = measure(path='FAR', net='0.00000000')
    empty = causes.combine([])
    assert empty == measure(end=None)
    pooled = causes.combine([empty, loss, causes.combine([win, flat])])
    assert json.loads(json.dumps(pooled)) == pooled
    assert pooled['TREND'] == loss['all'] and pooled['TACTICAL'] == win['all'] and pooled['FAR'] == flat['all']
    total = pooled['all']['total']
    assert total == dict(closed=3, wins=1, losses=1, flat=1, net='-1.22999999', win_net='4.00000001',
                         loss_net='-5.23')
    assert pooled['all']['reason'] == {'TRAILING_CLOSE、STOP': total}
    assert pooled['all']['handover']['no'] == total


@pytest.mark.parametrize('start,end,key', [(2, 45, 'by_third'), (2, 46, 'after_third'), (46, 60, 'not_opened')])
def test_native_receipt_not_order_or_modeled_price_clock_decides_timing(start, end, key):
    group = measure(start=start, end=end)['all']
    assert group['timing'][key] == group['total']


def test_only_held_closed_edges_with_horizon_after_actual_signal():
    bars, record, stats, points, _ = account(start=47, end=89, delay=3)
    result = causes.measure(bars, record, stats)
    assert result['all']['timing']['by_third']['closed'] == 1
    points[5]['close'] = '100'
    assert causes.measure(bars, record, stats) == causes.combine([])
    del bars[(*PAIR, START + timedelta(minutes=90))]
    assert causes.measure(bars, record, stats) == causes.combine([])


def test_paired_keys_are_exact_settled_identifiers_and_only_published_on_success():
    bars, record, stats, points, body = account('SHORT', start=47, end=89, delay=3)
    keys = set()
    causes.measure(bars, record, stats, keys=keys)
    assert keys == {(PAIR[0], 'SHORT', '15m', clock(45), clock(46))}
    with pytest.raises(ValueError, match='CARRY_KEY_SCOPE'):
        causes.measure(bars, record, stats, keys=keys)
    keys.clear()
    points[5]['close'] = '100'
    causes.measure(bars, record, stats, keys=keys)
    assert not keys
    points[5]['close'] = '96'
    body['filters'][0]['path'] = 'INVALID'
    with pytest.raises(ValueError, match='CARRY_PATH'):
        causes.measure(bars, record, stats, keys=keys)
    assert not keys


@pytest.mark.parametrize('side,entry,beyond', [('LONG', '104', '105'), ('SHORT', '96', '95')])
def test_favorable_needs_a_held_close_not_a_wick_pending_fill_or_post_exit_price(side, entry, beyond):
    bars, record, stats, points, _ = account(side, start=17, end=46, entry=entry)
    for index in (1, 3, 4):
        points[index]['close'] = beyond
    points[2].update(low='1', high='500')
    group = causes.measure(bars, record, stats)['all']
    assert group['favorable']['no']['losses'] == 1
    points[2]['close'] = beyond
    assert causes.measure(bars, record, stats)['all']['favorable']['yes']['loss_net'] == '-5.23'
    assert measure(side, entry=entry, end=10)['all']['favorable']['unknown']['closed'] == 1


def test_fifo_after_add_and_reduction_and_only_actual_final_exit_reason():
    bars, record, stats, points, body = account(changes=[(17, 'OPEN', '108'), (35, 'REDUCE', '103')], end=65)
    points[2]['close'] = '106'  # Weighted cost, not favorable.
    points[3]['close'] = '107'  # Only the higher-priced lot remains.
    body['attempts'].append(dict(body['attempts'][-1], orders=[], reasons=['ABANDONED']))
    before = deepcopy(record)
    result = causes.measure(bars, record, stats)['all']
    assert record == before and result['favorable']['no'] == result['total']
    assert set(result['reason']) == {'TRAILING_CLOSE、STOP'}
    points[3]['close'] = '109'
    assert causes.measure(bars, record, stats)['all']['favorable']['yes'] == result['total']
    points[3]['close'] = '107'
    points[4]['epoch'] = 2
    assert causes.measure(bars, record, stats)['all']['favorable']['unknown'] == result['total']


@pytest.mark.parametrize('safe', [3, 6])
def test_verified_early_and_ordinary_handover_without_changing_entry_frequency(safe):
    bars, record, stats, points, body = account(entry='103', end=100)
    for i in range(1, safe + 1):
        body['management'].append(dict(at=clock(i * 15), contract=PAIR[0], frequency='15m', side='LONG',
                                       quantity=1, safe=i, previous_breach=False, status='HOLD', counter=False,
                                       reasons=[], handover=None, gross='1'))
    current = points[safe]
    previous, upper = dict(points[0], ema='96'), dict(points[2], dif='1', dea='0')
    bars[PAIR[0], '30m', causes.AT(upper['bar_end'])] = previous, upper
    handover = dict(active_frequency='30m', active_since=current['confirmed_at'], upper_end=upper['bar_end'])
    if safe == 3:
        handover['evidence'] = 'subing_evolve_management_v1:early:' + current['source']
        handover['early'] = dict(basis_since=clock(2), known_at=upper['confirmed_at'], previous=previous['source'],
                                 previous_ema=previous['ema'], **{k: upper[k] for k in ('ema', 'dif', 'dea',
                                                                                     'source', 'close')})
    body['management'][-1].update(status='HANDOVER', handover=handover)
    result = causes.measure(bars, record, stats)['all']
    assert result['handover']['yes'] == result['favorable']['yes'] == result['total']
    handover['upper_end'] = current['bar_end']
    with pytest.raises(ValueError, match='EARLY_CLOCK'):
        causes.measure(bars, record, stats)


@pytest.mark.parametrize('tamper', ['order', 'reason', 'timing', 'money', 'sum'])
def test_order_identity_and_sums_fail_closed(tamper):
    bars, record, stats, _, body = account()
    result = causes.measure(bars, record, stats)
    if tamper == 'order':
        body['native_fills'][-1]['signal_id'] = 'unmatched'
    elif tamper == 'reason':
        body['attempts'][-1]['reasons'] = []
    elif tamper == 'timing':
        result['TREND']['timing']['after_third']['losses'] = 0
    elif tamper == 'money':
        result['TREND']['handover']['no']['loss_net'] = '-0.20'
    else:
        result['all']['total']['net'] = '1'
    with pytest.raises(ValueError, match='CARRY_'):
        if tamper in ('order', 'reason'):
            causes.measure(bars, record, stats)
        else:
            causes.combine([result])

def test_timing_and_gross_fee_attribution():
    group = measure(net='-0.25')['TREND']
    assert group['fee_erased']['yes'] == group['total']
    assert group['timed_reason']['after_third/TRAILING_CLOSE、STOP'] == group['total']
    assert measure(net='-2')['all']['fee_erased']['no']['losses'] == 1


@pytest.mark.parametrize('side,price', [('LONG', '104'), ('SHORT', '96')])
def test_third_mark_disambiguates_favorable_earlier_and_pending_exits(side, price):
    bars, record, stats, points, _ = account(side, entry=price, end=55)
    sign = 1 if side == 'LONG' else -1
    points[1]['close'] = str(int(price) + sign)
    for move, state in [(-1, 'negative'), (0, 'flat'), (1, 'positive')]:
        points[3]['close'] = str(int(price) + move * sign)
        group = causes.measure(bars, record, stats)['all']
        assert group['favorable']['yes'] == group['total']
        assert group['third_mark'][state] == group['third_reason'][state + '/TRAILING_CLOSE、STOP'] == group['total']
    for end, state in [(46, 'unknown'), (45, 'by_third')]:
        assert measure(side, entry=price, end=end)['all']['third_mark'][state]['closed'] == 1
    assert measure(side, entry=price, start=47, end=55)['all']['third_mark']['not_opened']['closed'] == 1


def test_third_mark_prices_only_remaining_fifo_quantity():
    bars, record, stats, points, _ = account(changes=[(17, 'OPEN', '108'), (35, 'REDUCE', '103')], end=65)
    points[3]['close'] = '107'
    assert causes.measure(bars, record, stats)['all']['third_mark']['negative']['losses'] == 1
