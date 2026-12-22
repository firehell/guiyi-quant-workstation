"""Small physical prefixes and controlled receipts. No engine or holdout access."""
from copy import deepcopy
from datetime import timezone

import pytest

from scripts.research import subing_evolve_receipts as reader
from tests.unit.subing_original.test_evolve_management import KEY, evidence, held, policy, setup_break, stamp


def bars_for(p):
    return {(KEY, freq, reader.AT(cur['bar_end'])): (prev, cur)
            for freq, rows in p.physical[KEY].data.items() for prev, cur in zip(rows, rows[1:])}


@pytest.mark.parametrize('arm', reader.ARMS)
def test_idle_receipts_have_no_approved_orders(arm):
    event = dict(contract=KEY, frequency='60m', at=stamp(0).isoformat(), side='LONG', action='SKIP',
                 reason='SKIP', kind='CROSS', source='physical', facts=dict(local='ALIGNED'))
    body = dict(filters=[event], applications=[], attempts=[], native_fills=[], management=[], add_checks=[])
    record = dict(snapshot=dict(arm=arm, entry=['60m']), result=dict(report=body, trades=[]))
    stats = dict(rounds=[], closed=0, wins=0, additions=0)
    result = reader.check_receipts(record, stats, {}, {(KEY, '60m', stamp(0), 'LONG'): event})
    assert result['flow']['crosses'] == 1
    assert all(result[k] == 0 for k in ('early', 'profit_floor', 'add_approved', 'add_loss', 'additions'))
    body['applications'].append(dict(frequency='15m'))
    with pytest.raises(ValueError, match='EVOLVE_ARM'):
        reader.check_receipts(record, stats, {}, {})


def early_record():
    p = held(policy.Early)
    for n in (15, 30, 45, 90):
        p.step(n)
    bars, body = bars_for(p), evidence(p)
    at = stamp(-1)
    ref, mark = p.physical[KEY].data['15m'][:2]
    bar = dict(ref, bar_end=at.isoformat(), confirmed_at=at.isoformat(), source='initial')
    bars[KEY, '15m', at] = dict(ref, bar_end=stamp(-16).isoformat(), confirmed_at=stamp(-16).isoformat(),
                                 ema='96'), bar
    event = dict(contract=KEY, frequency='15m', at=bar['bar_end'], side='LONG', action='OPEN',
                 reason='PASS', kind='CROSS', source=bar['source'], cross_at=bar['bar_end'], scale=1,
                 structure={}, aligned=True, light=False, quick=False, band=dict(mean_tr='5'),
                 facts=dict(local='ALIGNED', ema=bar['ema'], upper={'1d': dict(against=False, known=stamp(-60).isoformat())}))
    chosen = dict(reader.prior.select([event])[at], day=bar['trading_day'], high=mark['high'])
    parent = 'run:' + reader.prior.digest([chosen, bar['source']])
    body.update(filters=[event], applications=[dict(chosen, status='QUEUED')], add_checks=[])
    source = dict(contract=KEY, signal_id='s', signal_bar_end=bar['bar_end'], role='OPEN', origin=bar['bar_end'],
                  signal_available_at=(at + reader.prior.direction.INTRADAY_AVAILABILITY).isoformat())
    order = dict(direction='LONG', native_order_id='one', native_order_at=stamp(0).isoformat(),
                 position_effect='OPEN', side='BUY', quantity=4)
    child = dict(order, status='FILLED', filled=4, candidate_bar_end=stamp(1).isoformat(),
                 candidate_open_at=stamp(0).isoformat())
    basis = dict(source=bar['source'], known_at=bar['confirmed_at'], ema=bar['ema'])
    attempt = dict(source, decision=parent, orders=[child], reasons=[], confirmed_basis=basis,
                   order_reference_price=bar['close'])
    fill = dict(source, **order, native_fill_at=stamp(1).isoformat(), modeled_fill_at=stamp(0).isoformat(),
                native_trade_id='first', price='100', positions_before={}, positions_after={KEY: 4})
    close = dict(child, native_order_id='two', native_order_at=stamp(99).isoformat(),
                 side='SELL', position_effect='CLOSE', candidate_bar_end=stamp(100).isoformat())
    body['attempts'] = [attempt, dict(contract=KEY, signal_id='exit', role='CLEAR', orders=[close], reasons=[])]
    body['native_fills'] = [fill, dict(fill, **close, role='CLEAR', native_trade_id='last',
                                       native_fill_at=stamp(100).isoformat(), modeled_fill_at=stamp(99).isoformat(),
                                       positions_after={})]
    trade = dict(native_entry_id='first', contract=KEY, direction='LONG', quantity=4, fees='2',
                 status='CLOSED', net_pnl='-1')
    row = dict(contract=KEY, signal_at=bar['bar_end'], frequency='15m', side='LONG', total_quantity=4,
               entry_id='first', entry_ids=['first'], closed=True, open_qty=0, net='-1')
    record = dict(snapshot=dict(arm='early', entry=['15m', '30m', '60m']), result=dict(report=body, trades=[trade]))
    stats = dict(run_id='run', rounds=[row], closed=1, wins=0, additions=0)
    return record, stats, bars, {(KEY, '15m', at, 'LONG'): event}


def test_early_keeps_actual_three_closes_and_full_tape_for_loss_counts():
    args = early_record()
    original = deepcopy(args)
    result = reader.check_receipts(*args)
    assert result['early'] == result['transfers'] == result['openings'] == 1
    assert result['flow']['positive'] == result['flow']['fees_erased'] == 1
    assert result['checkpoints'] == {'3': 1} and args == original
    args[2][KEY, '30m', stamp(30)][1]['close'] = '105'
    with pytest.raises(ValueError, match='EARLY_BAR'):
        reader.check_receipts(*args)


def test_order_only_view_cannot_hide_wrong_position_or_unpinned_basis():
    args = early_record()
    body = args[0]['result']['report']
    body['management'][-1]['quantity'] += 1
    with pytest.raises(ValueError, match='EARLY_POSITION'):
        reader.check_receipts(*args)
    body['management'][-1]['quantity'] -= 1
    body['attempts'][0]['confirmed_basis']['ema'] = '0'
    with pytest.raises(ValueError, match='PINNED_BASIS'):
        reader.check_receipts(*args)


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
def test_floor_is_linked_to_physical_close_and_actual_fill(side):
    p = held(policy.Protect, side)
    p.step(15, close=str(100 + p.sign * 5))
    body = evidence(p)
    body['applications'][0].update(target='5')
    body['native_fills'][0].update(price='100')
    assert reader._management(body, 'protect', bars_for(p)) == (1, 0)
    with pytest.raises(ValueError, match='PROFIT_FLOOR'):
        reader._management(body, 'rules', bars_for(p))
    body['native_fills'][0].update(price='99')
    with pytest.raises(ValueError, match='PROFIT_FLOOR'):
        reader._management(body, 'protect', bars_for(p))


def test_add_loss_is_a_reduction_obligation_linked_to_live_extra_lots():
    p = held(policy.Protect)
    body = evidence(p)
    first = body['native_fills'][0]
    body['native_fills'].append(dict(first, quantity=2, native_trade_id='second', price='102',
                                     native_fill_at=stamp(25).isoformat()))
    body['management'].append(dict(contract=KEY, at=stamp(26).isoformat(), side='LONG', quantity=6,
                                   status='REDUCE', reasons=[policy.holding.ADD_LOSS], handover=None,
                                   add_quantity=2, target_quantity=4, add_gross='-20', add_fill='second', add_price='102'))
    assert reader._management(body, 'add', {}) == (0, 1)
    body['management'][0]['at'] = stamp(25).isoformat()
    with pytest.raises(ValueError, match='ADD_LOSS'):
        reader._management(body, 'add', {})


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
def test_new_add_verifies_prior_four_and_counts_approved_separately(side):
    args, rows = setup_break(side)
    _, _, key, freq, first, _, signal = args
    for (_, at), mark in args[1].items():
        mark.execution.bar.source_identity = 'pin:' + at.astimezone(timezone.utc).isoformat()
    files = [[key, 'pin']]
    proof = dict(policy.confirm(*args), parent='base', prior_reason=policy.add.confirm(*args)['reason'])
    fill = dict(contract=key, direction=side, signal_bar_end=signal.isoformat(), trading_day=str(first.trading_day),
                native_fill_at=first.fill_at.isoformat(), native_order_id='entry', position_effect='OPEN',
                quantity=1, price='110')
    app = dict(contract=key, frequency=freq, at=signal.isoformat(), status='QUEUED')
    body = dict(native_fills=[fill], applications=[app], add_checks=[proof], attempts=[
        dict(decision='base', orders=[dict(native_order_id='entry', filled=1, quantity=1)]),
        dict(decision='extra', add_to='base', orders=[])])
    bars = {(key, freq, reader.AT(b['bar_end'])): (a, b) for a, b in zip(rows, rows[1:])}
    assert reader._adds(body, 'add', bars, files) == dict(
        add_approved=1, prior_checks={'NO_FIRST_BREAK': 1}, add_comparison={'NO_FIRST_BREAK': 1})
    with pytest.raises(ValueError, match='ADD_REBREAK'):
        reader._adds(body, 'add', bars, [[key, 'other-pin']])
    proof['rebreak']['oi'] = proof['rebreak']['previous_oi']
    with pytest.raises(ValueError, match='ADD_REBREAK'):
        reader._adds(body, 'add', bars, files)
    proof['rebreak']['oi'] = '1009'
    rows[3]['source'] = 'other-contract'
    with pytest.raises(ValueError, match='ADD_BREAKOUT'):
        reader._adds(body, 'add', bars, files)
