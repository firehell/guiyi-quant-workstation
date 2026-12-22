"""Small receipt ledgers for the independent dynamic-account readback."""
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace as Obj

import pytest

from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import MINUTE, Session
from scripts.research import subing_course_audit as course
from scripts.research.subing_dynamic_audit import audit
from tests.unit.subing_original.test_course_audit import fixture


def added(sign=1, *, mode='split'):
    """Enter twice. Close at a price between the entries, or mark at that price."""
    start = datetime.fromisoformat('2023-01-03T09:00:00+08:00')
    day, key = start.date(), 'JM2305'
    session = Session(day, start, start + 90 * MINUTE)
    direction = 'LONG' if sign > 0 else 'SHORT'
    rank = [dict(trading_day=str(day), contract=key, first_session_open=start.isoformat())]
    cfg = Obj(contract=key, product='jm', signal_frequency='15m', commission_multiplier=D(1))
    terms = {day: dict(commission_type='by_volume', open_commission='1', close_commission_today='1')}
    costs = DatedCosts(Path('fixture'), '', 'demo', terms, terms, key, '', (), {},
                       quantity_limits={day: (1, 10, 4)})
    settle = D(100 + 7 * sign)
    packet = Obj(minutes={}, paths=[Path(key + '.h5')], days={
        day: Obj(previous_settlement=D(100), settlement=settle, limit_down=D(50), limit_up=D(150))})
    attempts, fills, trades = [], [], []
    quantity = 0

    def fill(n, name, role, requested, qty, distance, *, add_to=None):
        nonlocal quantity
        opening = role == 'OPEN'
        price = D(100 + distance * sign)
        buy = (sign == 1) == opening
        signal = start + n * MINUTE
        submitted, stamp = signal + MINUTE, signal + 2 * MINUTE
        packet.minutes.setdefault(signal, Obj(session=session, end=signal, close=price))
        packet.minutes[stamp] = Obj(session=session, end=stamp, volume=qty,
                                    open=price - (D('0.5') if buy else D('-0.5')))
        common = dict(signal_id=name, contract=key, role=role, signal_bar_end=signal.isoformat(),
                      origin=signal.isoformat() if opening else None)
        child = dict(native_order_id=str(n), native_order_at=submitted.isoformat(),
                     position_effect='OPEN' if opening else 'CLOSE_TODAY',
                     direction=direction, side='BUY' if buy else 'SELL')
        order = dict(child, quantity=requested, filled=qty, candidate_bar_end=stamp.isoformat(),
                     status='FILLED' if requested == qty else 'CANCELLED')
        attempt = dict(common, decision='decision-' + name, orders=[order], reasons=[])
        if add_to:
            attempt['add_to'] = add_to
        attempts.append(attempt)
        before = quantity
        quantity += qty if opening else -qty
        row = dict(common, **child, native_trade_id=str(n), trading_day=str(day), quantity=qty,
                   price=str(price), fee=str(qty), modeled_fill_at=submitted.isoformat(),
                   native_fill_at=stamp.isoformat(), signal_available_at=(signal + timedelta(seconds=2)).isoformat(),
                   positions_before={key: sign * before} if before else {},
                   positions_after={key: sign * quantity} if quantity else {})
        fills.append(row)
        return row

    def trade(entry, qty, close=None):
        t = dict(native_entry_id=entry['native_trade_id'], entry_signal_id=entry['signal_id'],
                 contract=key, direction=direction, entry_at=entry['modeled_fill_at'],
                 entry_price=entry['price'], quantity=qty)
        gross = (420 if entry is first else -180) * qty
        if close:
            t.update(native_exit_id=close['native_trade_id'], exit_signal_id=close['signal_id'],
                     exit_at=close['modeled_fill_at'], exit_price=close['price'],
                     status='CLOSED', fees=str(2 * qty), net_pnl=str(gross - 2 * qty))
        else:
            t.update(status='OPEN', fees=str(qty), net_pnl=None, unrealized_pnl=str(gross),
                     marked_at=session.end.isoformat(), mark_price=str(settle))
        trades.append(t)

    first = fill(15, 'initial', 'OPEN', 2, 2, 0)
    extra = 1 if mode == 'partial_add' else 2
    second = fill(30, 'more', 'OPEN', 2, extra, 10, add_to='decision-initial')
    if mode == 'split':
        close = fill(45, 'clear', 'CLEAR', 4, 3, 7)
        trade(first, 2, close)
        trade(second, 1, close)
        trade(second, 1, fill(47, 'clear', 'CLEAR', 1, 1, 7))
    elif mode == 'partial_add':
        close = fill(45, 'clear', 'CLEAR', 3, 3, 7)
        trade(first, 2, close)
        trade(second, 1, close)
    elif mode == 'reduce':
        trade(first, 1, fill(45, 'reduce', 'REDUCE', 1, 1, 7))
        close = fill(60, 'clear', 'CLEAR', 3, 3, 7)
        trade(first, 1, close)
        trade(second, 2, close)
    elif mode == 'first_closed':
        trade(first, 2, fill(45, 'reduce', 'REDUCE', 2, 2, 7))
        trade(second, 2)
    else:
        trade(first, 2)
        trade(second, 2)
    terminal = [r for r in trades if r['status'] == 'OPEN']
    fees = 2 * (2 + extra) - quantity
    gross = 840 - 180 * extra
    net = gross - fees
    mark = dict(contract=key, previous_settlement='100', settlement=str(settle), previous_quantity=0,
                quantity=sign * quantity, fees=str(fees), gross=str(gross), net=str(net))
    point = dict(at=session.end.isoformat(), trading_day=str(day), equity=str(1000000 + net))
    settlement = dict(point, contract=key, marks=[mark], settlement_price=str(settle), fees=str(fees),
                      previous_equity='1000000', positions=fills[-1]['positions_after'],
                      after={'native_equity': {'repr': point['equity']}})
    application = dict(contract=key, at=first['signal_bar_end'], side=direction, status='QUEUED',
                       origin=first['origin'], frequency='15m')
    report = dict(native_fills=fills, attempts=attempts, applications=[application], rollovers=[],
                  terminal_position=terminal[0] if terminal else None, evaluation_initial_equity='1000000',
                  initial_position='FLAT', money_policy=dict(slippage_ticks=1), native_settlements=[settlement],
                  evaluation_trading_days=[str(day)], dated_cost_profiles={key: dict(cost_rows_sha256='demo')})
    count = 2 - len(terminal)
    metrics = dict(trade_count=dict(value=count), win_rate=dict(value={0: None, 1: '1', 2: '0.5'}[count]),
                   max_drawdown=dict(value='0'), net_return=dict(value=str(D(net) / 1000000)))
    result = dict(report=report, trades=trades, summary=dict(metrics=metrics), equity=[dict(point, drawdown='0')])
    return result, [(cfg, packet, costs)], rank


@pytest.mark.parametrize('partial', [True, False])
def test_no_addition_matches_course_across_roll_and_terminal(partial):
    args = fixture(-1, partial=partial)
    expected = course.audit(*args, 1)
    actual = audit(*args, 1)
    assert actual['additions'] == 0
    for field, value in expected.items():
        if field == 'rounds':
            for before, after in zip(value, actual[field], strict=True):
                assert before.items() <= after.items()
        else:
            assert actual[field] == value


@pytest.mark.parametrize('mode', ['split', 'reduce'])
@pytest.mark.parametrize('sign', [-1, 1])
def test_one_round_two_native_entries_exit_shared_across_legs(sign, mode):
    args = added(sign, mode=mode)
    before = deepcopy(args[0])
    data = audit(*args, 1)
    assert args[0] == before
    assert (data['closed'], data['wins'], data['additions'], data['applications']) == (1, 1, 1, 1)
    assert (data['native_closed'], data['native_wins']) == (2, 1)
    assert D(data['win_rate_pct']) == 100 and D(data['native_win_rate_pct']) == 50
    row, = data['rounds']
    assert row['entry_ids'] == ['15', '30'] and row['entry_id'] == '15'
    assert (row['quantity'], row['total_quantity'], row['additions'], row['open_qty']) == (2, 4, 1, 0)
    assert D(data['net']) == D(row['net']) == 472 and D(data['fees']) == 8
    assert data['by_frequency']['15m']['closed'] == 1
    assert data['by_side'][row['side']]['wins'] == 1


def test_partial_addition_uses_only_the_receipted_quantity():
    data = audit(*added(mode='partial_add'), 1)
    row, = data['rounds']
    assert row['quantity'] == 2 and row['total_quantity'] == 3
    assert D(row['net']) == 654 and D(data['fees']) == 6


@pytest.mark.parametrize('mode,qty,legs', [('first_closed', 2, 1), ('both_open', 4, 0)])
def test_unfinished_round_includes_all_marks_and_realized_legs(mode, qty, legs):
    result, specs, rank = added(mode=mode)
    data = audit(result, specs, rank, 1)
    assert data['native_closed'] == data['native_wins'] == legs
    assert data['closed'] == data['wins'] == 0 and data['win_rate_pct'] is None
    assert data['open_qty'] == qty and D(data['net']) == 472 + qty
    assert not data['rounds'][0]['closed']
    result['report']['terminal_positions'] = [t for t in result['trades'] if t['status'] == 'OPEN']
    assert audit(result, specs, rank, 1) == data
    result['report']['terminal_positions'].pop()
    with pytest.raises(ValueError):
        audit(result, specs, rank, 1)


@pytest.mark.parametrize('case', [
    'wrong_parent', 'unlabelled', 'wrong_origin', 'wrong_time', 'opposite', 'wrong_day', 'after_reduce',
    'wrong_size', 'losing', 'after_transfer', 'partial_anchor',
    'second_add', 'initial_labelled', 'fake_application', 'daily_limit', 'peer_qty', 'fifo', 'leg_fee',
    'exit_fee', 'leg_win', 'count', 'terminal', 'terminal_fee', 'terminal_qty', 'terminal_price',
])
def test_reject_wrong_parent_fifo_account_or_receipt(case):
    result, specs, rank = added(mode='both_open' if case.startswith('terminal') else 'reduce')
    r, trades = result['report'], result['trades']
    attempts, fills = r['attempts'], r['native_fills']
    add, more = attempts[1], fills[1]
    if case == 'wrong_parent':
        add['add_to'] = 'initial'
    elif case == 'unlabelled':
        del add['add_to']
    elif case == 'wrong_origin':
        add['origin'] = more['origin'] = fills[0]['origin']
    elif case == 'wrong_time':
        add['origin'] = more['origin'] = add['signal_bar_end'] = more['signal_bar_end'] = fills[0]['native_fill_at']
        more['signal_available_at'] = (datetime.fromisoformat(more['origin']) + timedelta(seconds=2)).isoformat()
    elif case == 'opposite':
        add['orders'][0]['direction'] = more['direction'] = 'SHORT'
    elif case == 'wrong_day':
        minute = specs[0][1].minutes[datetime.fromisoformat(more['origin'])]
        minute.session = Obj(day=minute.session.day + timedelta(days=1))
    elif case == 'after_reduce':
        attempts[1], attempts[2] = attempts[2], attempts[1]
    elif case == 'wrong_size':
        add['orders'][0].update(quantity=3, status='CANCELLED')
        specs[0][2].quantity_limits[datetime.fromisoformat(more['origin']).date()] = (1, 10, 5)
    elif case == 'losing':
        specs[0][1].minutes[datetime.fromisoformat(more['origin'])].close = D(99)
    elif case == 'after_transfer':
        r['management'] = [dict(contract=more['contract'], at=more['origin'], status='HANDOVER')]
    elif case == 'partial_anchor':
        attempts[0]['orders'][0].update(quantity=3, status='CANCELLED')
    elif case == 'second_add':
        attempts.insert(2, dict(add, signal_id='another', orders=[]))
    elif case == 'initial_labelled':
        attempts[0]['add_to'] = 'another'
    elif case == 'fake_application':
        r['applications'].append(dict(r['applications'][0], at=more['origin'], origin=more['origin']))
    elif case == 'daily_limit':
        specs[0][2].quantity_limits[datetime.fromisoformat(more['origin']).date()] = (1, 10, 3)
    elif case == 'peer_qty':
        trades[1]['quantity'] = 2
    elif case == 'fifo':
        # The first and second close have the same price. Swapping the two exit
        # allocations preserves every lot total, fee and PnL but violates FIFO.
        for k in ('native_entry_id', 'entry_signal_id', 'entry_at', 'entry_price'):
            trades[0][k] = trades[2][k]
        trades[0].update(net_pnl='-182')
        trades[1].update(quantity=2, net_pnl='836', fees='4')
        trades[2].update(quantity=1, net_pnl='-182', fees='2')
    elif case == 'leg_fee':
        trades[2]['fees'] = '6'
    elif case == 'exit_fee':
        fills[-1]['fee'] = '1'
    elif case == 'leg_win':
        result['summary']['metrics']['win_rate']['value'] = '1'
    elif case == 'count':
        result['summary']['metrics']['trade_count']['value'] = 1
    elif case == 'terminal':
        result['report']['terminal_position'] = trades[-1]
    elif case == 'terminal_fee':
        trades[-1]['fees'] = '4'
    elif case == 'terminal_qty':
        trades.pop()
    elif case == 'terminal_price':
        trades[-1]['mark_price'] = '106'
    with pytest.raises(ValueError):
        audit(result, specs, rank, 1)
