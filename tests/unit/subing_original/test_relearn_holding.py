"""Offline callback tests. No market reload, matching engine or prepared answers."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace as Obj

import pytest

from guiyi_quant.subing_original.account import Lot, OpenRequest, OrderEvent, ResearchPolicy, SubmitExit
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research.subing_dynamic_management import Book
from scripts.research import subing_relearn_holding as policy
from tests.unit.subing_original.test_course_holding import DAY, KEY, MINUTE, START, Study
from tests.unit.subing_original.test_dynamic_confirmed import reduce


def setup(side='LONG', freq='15m', *, opened=True, **options):
    case = Study(side, freq, qty=4)
    physical = case.physical[KEY]
    points = {f: {end: dict(ready=True, source=r['source'], confirmed_at=r['confirmed_at'],
                            confirmed_divergence=None, recent_low=None, recent_high=None)
                  for end, r in zip(physical.ends[f], rows, strict=True)} for f, rows in physical.data.items()}
    case.m = case.managers[KEY] = policy.Manager(physical, case.book, case.managed, 'daily', points)
    case.context = dict(counter=False, high='110', day=DAY.isoformat(), quick=False, target='5', light=False)
    case.context.update(options)
    case.intent = EntryIntent('open', 'rb', KEY, side, START + policy.base.p9.TICK, freq, START, DAY)
    case.m.entry_context = case.context
    case.m.queue(case.intent)
    if opened:
        case.m.receive(case.book.round_legs[KEY][0])
    return case


def minute(case, n, close):
    mark = case.point(n, close)
    case.book.observe(mark, D(1000000), D(1000000))
    case.sync_exit(KEY)
    return case.m.minute_mark(mark)


def test_frozen_pre_entry_high_requires_strict_completed_close_and_no_prior_exit():
    p = setup('SHORT')
    p.context.update(high='200')  # caller's mutable scratch row cannot change a queued entry
    p.step(15, close='110', high='112', ema='113')
    assert not p.m.pending
    p.step(30, close='111', high='112', ema='113')
    assert p.m.pending.reasons == (policy.DAY_HIGH,) and p.m.pending.quantity == 4
    assert p.managed[-1]['entry_high'] == '110' and p.managed[-1]['high_rule'] == policy.DAY_HIGH_OWNER
    assert p.managed[-1]['high_through'] == START.isoformat()
    assert p.m.state.quantity == 4
    assert not minute(p, 350, 111) and p.m.pending.reasons == (policy.DAY_HIGH,)


def test_other_trading_day_has_no_fixed_high_and_long_does_not_apply_it():
    p = setup('SHORT')
    _, bar = p.m.physical.pair('15m', START + 15*MINUTE)
    other = replace(bar, trading_day=DAY + timedelta(days=1), close=D(111), high=D(112), ema=D(113))
    assert p.m._protection(other, D(-440), 'NONE') == (None, None)
    p = setup()
    p.step(15, close='111', high='112')
    assert not p.m.pending


def test_day_high_clears_the_actual_remaining_quantity():
    p = setup('SHORT')
    p.step(15, close='111', high='112', ema='106')
    assert p.m.pending.reasons == (policy.base.b19.B19,)
    p = setup('SHORT', high='112')
    p.step(15, close='111', high='112', ema='114')
    reduce(p, 16)
    p.step(30, close='113', high='114', ema='114')
    assert p.m.pending.quantity == 3 and p.m.pending.reasons == (policy.DAY_HIGH,)


@pytest.mark.parametrize('freq,pnl,reason', [('15m', 104, policy.COUNTER), ('30m', 100, policy.COUNTER),
                                             ('60m', 99, policy.COUNTER),
                                             ('15m', 99, policy.base.timing.TAIL_REASON)])
def test_counter_closes_at_tail_and_keeps_p14_priority(freq, pnl, reason):
    p = setup('LONG', freq, counter=True)
    assert minute(p, 349, pnl) is None
    order = minute(p, 350, pnl)
    assert order.reasons == (reason,) and order.action == 'CLEAR'
    assert order.confirmed_at > START + 350*MINUTE
    p.book.apply(SubmitExit(order))
    assert p.m.pending == p.book.pending_exits[KEY] and p.m.state.quantity == 4
    assert minute(p, 351, pnl) is None and p.m.pending == order


def test_counter_tail_supersedes_reduction_but_keeps_hard_clear():
    p = setup(counter=True)
    p.step(15, dif='-1')
    assert p.m.pending.action == 'REDUCE'
    order = minute(p, 350, 104)
    p.book.apply(SubmitExit(order))
    assert order.quantity == 4 and p.m.pending == p.book.pending_exits[KEY]
    p = setup(counter=True)
    p.step(15, low='84', close='85')
    assert not minute(p, 350, 102)
    assert p.m.pending.reasons == (policy.base.p9.REASON,)
    assert not minute(setup(), 350, 104)


@pytest.mark.parametrize('side,close', [('LONG', '105'), ('SHORT', '95')])
def test_quick_only_at_frozen_threshold_on_active_period(side, close):
    p = setup(side, quick=True)
    p.step(15)
    assert not p.m.pending
    p.step(30, close=close)
    assert p.m.pending.reasons == (policy.CASH,)
    for opts in (dict(quick=False), dict(quick=True, target=None)):
        p = setup(side, **opts)
        p.step(15, close=close)
        assert not p.m.pending


def test_quick_uses_current_lots_after_receipted_addition():
    p = setup(quick=True)
    fill = p.book.round_legs[KEY][0]
    stamp = START + 2*MINUTE
    add = replace(fill, fill_id='second', decision_id='add', price=D(104), bar_end=stamp, fill_at=stamp)
    p.book.positions[KEY].lots.append(Lot(add.quantity, add.price, DAY))
    p.book.round_legs[KEY].append(add)
    p.m.queued_add = 'add'
    p.m.receive(add)
    p.step(15, close='106')
    assert not p.m.pending
    p.step(30, close='107')
    assert p.m.pending.quantity == 8 and p.m.pending.reasons == (policy.CASH,)


def test_diagnostic_only_until_six_then_no_quick_target_on_new_basis():
    p = setup(quick=True)
    for n in range(15, 91, 15):
        p.step(n)
    assert [r['checkpoint']['bar'] for r in p.managed if 'checkpoint' in r] == [3, 5]
    assert p.managed[2]['checkpoint']['intent'] and p.managed[4]['checkpoint']['intent']
    assert [r['status'] for r in p.managed] == ['HOLD'] * 5 + ['HANDOVER']
    assert p.managed[-1]['basis_bars'] == 6 and not p.m.basis_bars
    p.step(120, close='106')
    assert p.managed[-1]['basis_bars'] == 1 and not p.m.pending


def test_counter_never_upgrades_and_eighth_does_not_read_same_clock_upper():
    p = setup(counter=True, light=True)
    p.m.physical.data['30m'][4].update(dif='-3')
    for n in range(15, 121, 15):
        p.step(n)
    assert p.m.state.period.active_frequency == '15m'
    assert all(r['status'] == 'HOLD' for r in p.managed)
    final = p.managed[-1]['checkpoint']
    assert final['bar'] == 8 and final['continuation'] and final['upper_support'] and not final['intent']
    assert final['upper_end'] == (START + 90*MINUTE).isoformat()
    assert p.managed[-1]['light']


def test_late_or_missing_upper_and_pending_exit_are_not_transfer_evidence():
    p = setup()
    p.m.physical.data['30m'][1]['confirmed_at'] = (START + 45*MINUTE).isoformat()
    for n in (15, 30, 45):
        p.step(n)
    diag = p.managed[-1]['checkpoint']
    assert not diag['intent'] and diag['upper_end'] is None and diag['upper_support'] is None
    p.step(60)
    p.step(75, low='84', close='85')
    assert not p.managed[-1]['checkpoint']['continuation']
    assert p.m.pending.reasons == (policy.base.p9.REASON,)


def test_no_favorable_wick_or_unsettled_quantity_and_no_retroactive_high():
    p = setup(quick=True)
    p.step(15, close='104', high='112')
    assert p.m.pending is None
    p.step(30, close='105')
    assert p.m.pending.action == 'CLEAR' and p.m.state.quantity == 4
    p = setup('SHORT', opened=False)
    late = replace(p.book.round_legs[KEY][0], fill_at=p.intent.confirmed_at, bar_end=p.intent.confirmed_at)
    with pytest.raises(ValueError, match='ENTRY_ANCHOR'):
        p.m.receive(late)
    assert p.m.state.quantity == 0


@pytest.mark.parametrize('bad', [dict(target='0'), dict(high='NaN'), dict(counter=1), dict(day='2000-01-01')])
def test_context_must_be_dated_before_queueing_and_not_reused(bad):
    with pytest.raises(ValueError):
        setup(**bad)
    p = setup(opened=False)
    p.m.cancel(OrderEvent('open', KEY, START+MINUTE, 'CANCELLED', 'ROLLOVER'))
    with pytest.raises(ValueError, match='ENTRY_CONTEXT'):
        p.m.queue(p.intent)


def callback(p, n, quantity, *, adding=False, already_closed=0):
    """Feed the actual two-leg book controlled partial callbacks in FIFO order."""
    book, stamp = p.book, START + n*MINUTE
    first = book.round_legs[KEY][0]
    order = (book.pending_opens if adding else book.pending_exits)[KEY]
    direction, price = first.side, D(100 + p.sign * 4)
    added = quantity if adding else book.round_legs[KEY][1].quantity
    base = first.quantity - already_closed - (0 if adding else quantity)
    lots = [Obj(price=first.price, quantity=base, day=DAY), Obj(price=price, quantity=added, day=DAY)]
    witness = Obj(realized_cash=D(999990), lots=lots,
                  trades=[dict(native_exit_id=str(n), quantity=quantity, net_pnl='1', fees='2')])
    leg = Obj(contract=KEY, witness=witness, costs=Obj(rows_sha256='cost'),
              packet=Obj(slice_hash='minute', minutes={stamp: Obj(session=Obj(day=DAY))}))
    row = dict(native_fill_at=stamp.isoformat(), native_trade_id=str(n), native_order_id=str(n),
               position_effect='OPEN' if adding else 'CLOSE_TODAY', direction=direction,
               quantity=quantity, price=str(price if adding else 100+p.sign*3), fee='1')
    attempt = dict(decision=order.decision_id if adding else order.intent_id, add_to='open' if adding else None,
                   orders=[dict(native_order_id=str(n), quantity=order.quantity if adding else order.remaining,
                                filled=quantity)])
    p.m.receive(book.receipt(leg, row, attempt))


def add(p, n=3, quantity=2):
    old = p.book
    book = Book('native', ResearchPolicy(('rb',)), calendar=(policy.base.p9.InstrumentDay(KEY, (p.session,)),))
    book.observe(p.point(n-1), D(1000000), D(1000000))
    book.positions, book.round_legs, book.plans = old.positions, old.round_legs, old.plans
    p.m.book = p.book = book
    p.m.queued_add, p.m.add_sent = 'add', True
    basis = book.positions[KEY]
    book.pending_opens[KEY] = OpenRequest('add', 'rb', KEY, basis.side, 4, START + (n-1)*MINUTE,
                                          basis.protective_stop, 'test', True)
    callback(p, n, quantity, adding=True)
    return p


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_loss_after_partial_add_restores_exposure_once_fifo_preserved(side):
    p = add(setup(side))
    loss = 100 + p.sign * 3
    assert p.m.state.quantity == 6
    assert not minute(p, 3, loss)  # fill candle is not the first full minute
    assert not minute(p, 4, 100 + p.sign * 4)  # zero gross remains open
    assert not minute(p, 5, 100 + p.sign * 5)
    order = minute(p, 6, loss)
    assert order.action == 'REDUCE' and order.quantity == 2 and order.reasons == (policy.ADD_LOSS,)
    assert p.m.state.quantity == 6 and order.confirmed_at > START + 6*MINUTE
    assert D(p.managed[-1]['gross']) > 0 and D(p.managed[-1]['add_gross']) == -20
    assert p.managed[-1]['target_quantity'] == 4
    p.book.apply(SubmitExit(order))
    assert not minute(p, 7, loss)
    callback(p, 8, 1)
    assert p.m.state.quantity == 5 and p.m.pending.remaining == 1 and p.m.pending == p.book.pending_exits[KEY]
    assert not minute(p, 9, loss)
    callback(p, 10, 1, already_closed=1)
    assert not p.m.pending and p.m.state.quantity == 4 and not minute(p, 11, loss)
    assert [(lot.quantity, lot.price) for lot in p.book.positions[KEY].lots] == [
        (2, D(100)), (2, D(100 + p.sign * 4))]


def test_management_review_keeps_one_action_and_does_not_transfer_a_losing_add():
    p = setup()
    for n in range(15, 76, 15):
        p.step(n)
    add(p, n=77, quantity=4)
    p.step(90, close='103')
    assert p.m.state.period.active_frequency == '15m'
    order = p.m.minute_mark(p.book.marks[KEY])
    assert order.quantity == 4 and len(p.managed) == 6
    assert p.managed[-1]['status'] == 'REDUCE' and not p.managed[-1]['safe']
    assert p.managed[-1]['reasons'] == [policy.ADD_LOSS]


def test_first_reduction_or_pending_protection_precludes_an_extra_order():
    p = add(setup())
    p.step(15, close='103', dif='-1')
    assert p.m.pending.reasons == ('A20_REVERSE_CROSS',)
    assert p.m.minute_mark(p.book.marks[KEY]) is None
    callback(p, 16, 1)
    assert p.m.state.quantity == 5 and not minute(p, 17, 102)
    p = add(setup())
    p.step(15, close='96', ema='97')
    assert p.m.pending.action == 'CLEAR' and p.m.minute_mark(p.book.marks[KEY]) is None
    p = add(setup())
    assert minute(p, 350, 99).reasons == (policy.base.timing.TAIL_REASON,)


def test_add_bound_to_opening_day_and_exposure_not_reset_on_later_day():
    p = setup()
    first = p.book.round_legs[KEY][0]
    later = START + MINUTE + timedelta(days=1)
    added = replace(first, fill_id='late', decision_id='add', fill_at=later, bar_end=later,
                    trading_day=DAY + timedelta(days=1))
    p.book.round_legs[KEY].append(added)
    p.m.queued_add = 'add'
    with pytest.raises(ValueError, match='ADD_LOT'):
        p.m.receive(added)
    assert p.m.state.quantity == 4
    p = add(setup())
    mark = p.point(1, 103)
    bar = replace(mark.execution.bar, bar_end=later, confirmed_at=later, trading_day=later.date(),
                  session_open_at=later-MINUTE, session_close_at=later+MINUTE)
    next_day = replace(mark, execution=replace(mark.execution, bar=bar,
                       facts=replace(mark.execution.facts, trading_day=later.date())),
                       received_at=later, facts_known_at=later-MINUTE)
    assert p.m.minute_mark(next_day).reasons == (policy.ADD_LOSS,)
