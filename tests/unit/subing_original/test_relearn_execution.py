"""Policy, holding and native callback boundaries, without starting a matching engine."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from scripts.research import subing_relearn_execution as execution
from tests.unit.subing_original.test_course_holding import DAY, KEY, MINUTE, START, Study


def stamp(n):
    return START + n * MINUTE


def case(side='LONG', *, light=False, counter=False, minimum=1, oi=101, arm='rules'):
    """A real Policy with controlled minutes, receipts and resting-order callbacks."""
    study = Study(side, open_position=False)
    part = study.physical[KEY]
    rows = part.data['15m']
    sign = 1 if side == 'LONG' else -1
    for r in rows[:5]:
        r.update(low='98', high='102', close='100')
    for i, (low, high, close, ema) in enumerate(((96, 105, 104, 100), (101, 105, 103, 101),
                                                  (103, 110, 108, 106)), 5):
        if sign < 0:
            low, high, close, ema = 200-high, 200-low, 200-close, 200-ema
        rows[i].update(low=str(low), high=str(high), close=str(close), ema=str(ema), volume=str(100+i))
    points = {'15m': {execution.AT(r['bar_end']): dict(r, ready=True, confirmed_divergence=None,
                      recent_low=None, recent_high=None) for r in rows}}
    signal = dict(side=side, contract=KEY, frequency='15m', at=stamp(75).isoformat(), wait=0,
                  origin=stamp(75).isoformat(), source=rows[5]['source'], ema='100', counter=counter,
                  light=light, quick=False, target=None, structure=dict(box_low=None, box_high=None))
    minutes, native = {}, {}
    session = NS(start=START, end=stamp(360), day=DAY)
    for n in (60, 75, 77, 90, 105, 107):
        row = rows[n // 15]
        mark = study.point(n, row['close'])
        bar = replace(mark.execution.bar, high=D(row['high']), low=D(row['low']),
                      open_interest=D(oi if n == 105 else 100))
        minutes[KEY, stamp(n)] = replace(mark, execution=replace(mark.execution, bar=bar), minimum_order=minimum)
        native[stamp(n)] = NS(end=stamp(n), session=session, close=bar.close, open=bar.open, volume=9)
    selected = execution.anchor({stamp(75): signal}, minutes)
    packet = NS(sessions=[session], minutes=native, days={DAY: NS(limit_down=D(10), limit_up=D(200))},
                slice_hash='fixture')
    cfg = NS(contract=KEY, product='rb', start=DAY, initial_capital=D(1000000), slippage_ticks=1,
             commission_multiplier=D(1))
    costs = NS(rows_sha256='terms')
    policy = execution.Policy('fixture', [(cfg, packet, costs)], study.physical, selected, 1, {KEY: points}, arm)
    assert execution.Run.leg_type is execution.Leg
    leg = object.__new__(execution.Leg)
    leg.manager = NS(policy=policy, schedule=selected, changed_at=None, minutes=minutes, identity='fixture',
                     applications=[], equity=[])
    leg.contract, leg.config, leg.packet, leg.costs = KEY, cfg, packet, costs
    leg.pending, leg.orders, leg.attempts = None, {}, []
    leg.multiplier = 10
    leg.rates = {DAY: dict(OPEN=D(1), scheme='BY_VOLUME', margin=D('.1'), short_margin=D('.1'))}
    leg.witness = NS(realized_cash=D(1000000), lots=[], trades=[])
    leg.witness.quantity = lambda: sum(lot.quantity for lot in leg.witness.lots)
    cancelled = []
    leg.env = NS(broker=NS(cancel_order=cancelled.append))
    leg.drive(native[stamp(75)], True, False)
    return NS(leg=leg, owner=policy.managers[KEY], book=policy.book, policy=policy, signal=signal,
              cancelled=cancelled, sign=sign, native=native)


def order(c, n, opening):
    attempt = c.leg.pending
    attempt['submitted'] = True
    req = c.book.pending_opens[KEY]
    child = dict(position_effect='OPEN', side='BUY' if c.sign > 0 else 'SELL', direction=req.side,
                 quantity=req.quantity, filled=0, candidate_bar_end=stamp(n).isoformat(), native_order_id=str(n),
                 candidate_open_at=stamp(n-1).isoformat(), native_order_at=stamp(n-1).isoformat())
    attempt['orders'].append(child)
    c.leg.orders[n] = NS(is_final=lambda: False), child, attempt
    c.native[stamp(n)].open = D(opening)
    c.leg.guard(stamp(n))
    return child


def opening_receipt(c, qty=None, n=77):
    opening = 100 + (4 if n == 77 else 8) * c.sign
    child = order(c, n, opening)
    assert not c.cancelled and 'candidate_guard' not in child
    qty = child['filled'] = qty or child['quantity']
    price = D(opening + c.sign)
    c.leg.witness.lots.append(NS(quantity=qty, price=price, day=DAY))
    row = dict(native_fill_at=stamp(n).isoformat(), position_effect='OPEN', native_order_id=str(n),
               contract=KEY, quantity=qty, direction=c.signal['side'], price=str(price),
               fee='1', native_trade_id=f'native-{n}')
    c.owner.receive(c.book.receipt(c.leg, row, c.leg.pending))
    c.leg.pending = None
    c.leg.orders.clear()
    c.leg.manager.changed_at = stamp(n)
    c.leg.drive(c.native[stamp(n)], True, False)


def continuation(c, qty=None):
    opening_receipt(c, qty)
    c.leg.drive(c.native[stamp(90)], True, False)
    assert not c.leg.pending and not c.policy.add_checks
    c.leg.drive(c.native[stamp(105)], True, False)


def test_anchor_freezes_only_the_correct_day_contract_and_completed_prefix():
    c = case('SHORT')
    ctx = c.owner._context
    assert ctx.high == 104 and ctx.through == stamp(75) < ctx.known_at < stamp(77)
    c.signal['high'] = '190'
    assert ctx.high == 104
    opening_receipt(c)
    row = c.owner.physical.data['15m'][6]
    row.update(high='108', close='105', ema='107')
    c.leg.manager.minutes[KEY, stamp(90)] = Study().point(90, 105)
    c.native[stamp(90)].close = D(105)
    c.leg.drive(c.native[stamp(90)], True, False)
    assert c.owner.pending.reasons == (execution.holding.DAY_HIGH,)
    assert c.leg.pending['role'] == 'CLEAR' and c.policy.managed[-1]['entry_high'] == '104'


def test_daily_high_includes_the_prior_night_but_excludes_other_days_contracts_and_future_wicks():
    marks = {}
    for n, day, key, high, active in (
            (90, DAY, KEY, 190, True), (75, DAY, KEY, 105, True), (70, DAY, 'RB2610', 180, False),
            (-720, DAY, KEY, 120, True), (-1440, DAY - timedelta(days=1), KEY, 170, True)):
        at = stamp(n)
        bar = NS(trading_day=day, physical_contract=key, frequency='1m', high=D(high), close=D(100),
                 observation_eligible=True, confirmed_at=at, bar_end=at, source_identity=str(n))
        marks[key, at] = NS(active_rank1=active, execution=NS(bar=bar), received_at=at)
    signal = dict(contract=KEY, at=stamp(75).isoformat())
    result = execution.anchor({stamp(75): signal}, marks)
    assert result[stamp(75)] == dict(signal, high='120', day=DAY.isoformat())


@pytest.mark.parametrize('problem', ['late', 'missing', 'different'])
def test_anchor_rejects_invalid_clock_or_identity(problem):
    c = case()
    key = (KEY, stamp(75))
    minutes = c.leg.manager.minutes
    if problem == 'late':
        minutes[key] = replace(minutes[key], received_at=stamp(76))
    elif problem == 'missing':
        del minutes[key]
    else:
        c.signal['contract'] = 'RB2610'
    with pytest.raises(ValueError, match='MINUTE_PREFIX|HIGH_'):
        execution.anchor({stamp(75): c.signal}, minutes)


def test_trial_size_never_rounds_up_or_bypasses_the_exchange_minimum():
    normal, light = case(), case(light=True)
    ordinary = normal.book.plans[normal.leg.pending['decision']][1]
    trial = light.book.plans[light.leg.pending['decision']][1]
    assert ordinary.target_lots == 2 and trial.target_lots == light.book.pending_opens[KEY].quantity == 1
    assert trial.target_loss == ordinary.loss_per_lot and trial.required_margin * 2 == ordinary.required_margin
    blocked = case(light=True, minimum=2)
    assert blocked.leg.manager.applications[-1]['status'] == 'TRIAL_BELOW_MINIMUM'
    assert not blocked.book.pending_opens and blocked.owner._context is None and not blocked.leg.pending
    denied = replace(ordinary, status='TRADE_BUDGET')
    assert execution.one_lot(denied, 1) is denied


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_guard_rejects_open_on_signal_line_even_when_slippage_hides_the_touch(side):
    c = case(side)
    child = order(c, 77, 100)
    assert child['candidate_guard'] == 'EMA_CROSSED_BEFORE_EXECUTION' and len(c.cancelled) == 1
    c.leg.orders.clear()
    c.leg.drive(c.native[stamp(77)], True, False)
    assert c.owner._context is None and not c.owner.state.pending_entry and not c.book.pending_opens
    assert not c.owner.state.quantity and not c.leg.pending


def test_existing_native_refusals_keep_priority():
    c = case()
    c.native[stamp(77)].volume = 0
    child = order(c, 77, 99)
    assert child['candidate_guard'] == 'FIRST_CANDIDATE_ZERO_VOLUME' and len(c.cancelled) == 1
    c = case()
    child = order(c, 77, 80)
    assert child['candidate_guard'] == 'P6_STOP_CROSSED' and len(c.cancelled) == 1


def test_candidate_cannot_depend_on_its_close_or_on_a_signal_confirmed_too_late():
    c = case()
    c.native[stamp(77)].close = D(80)
    assert not order(c, 77, 101).get('candidate_guard') and not c.cancelled
    c = case()
    c.owner.physical.data['15m'][5]['confirmed_at'] = stamp(77).isoformat()
    with pytest.raises(ValueError, match='CANDIDATE_CLOCK'):
        order(c, 77, 101)


def test_same_day_guard_rejects_a_carried_opening():
    c = case()
    ctx = c.owner._context
    c.owner._context = replace(ctx, day=DAY - timedelta(days=1))
    child = order(c, 77, 104)
    assert child['candidate_guard'] == 'STALE_TRADING_DAY' and len(c.cancelled) == 1


def test_refusal_uses_trading_day_and_local_countertrend_clock():
    ctx = case(counter=True).owner._context

    def why(at, day=DAY):
        return execution.refusal(ctx, at, day, 'LONG', D(102), D(103), D(100))

    assert why(stamp(349)) is None and why(stamp(350)) == 'COUNTER_TAIL'
    assert why(stamp(-720)) is None  # previous calendar date at 21:00 local
    assert why(stamp(1), DAY + timedelta(days=1)) == 'STALE_TRADING_DAY'
    assert execution.refusal(ctx, stamp(1), DAY, 'SHORT', D(99), D(100), D(100)) == 'EMA_CROSSED_BEFORE_EXECUTION'


@pytest.mark.parametrize(('options', 'reason'), [
    (dict(counter=True), 'COUNTER'), (dict(light=True), 'LIGHT'), (dict(oi=100), 'OI_NOT_UP')])
def test_weak_evidence_or_trial_is_not_an_add_order(options, reason):
    c = case(**options)
    continuation(c)
    assert c.policy.add_checks[-1]['reason'] == reason and not c.policy.add_checks[-1]['allow']
    assert not c.owner.add_sent and not c.leg.pending and not c.book.pending_opens


def test_partial_opening_receipt_cannot_be_topped_up():
    c = case()
    continuation(c, qty=1)
    assert c.owner.state.quantity == 1 and not c.policy.add_checks and not c.leg.pending


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_add_uses_new_signal_ema_and_cancellation_leaves_first_lots_and_context_intact(side):
    c = case(side)
    ctx = c.owner._context
    continuation(c)
    plan = c.leg.pending
    assert c.policy.add_checks[-1]['allow'] and plan['add_to'] == ctx.position_id
    assert plan['signal_bar_end'] == stamp(105).isoformat() and c.owner.queued_add == plan['decision']
    assert c.owner.state.quantity == c.book.pending_opens[KEY].quantity == 2
    child = order(c, 107, 100 + 6*c.sign)
    assert child['candidate_guard'] == 'EMA_CROSSED_BEFORE_EXECUTION' and len(c.cancelled) == 1
    c.leg.orders.clear()
    c.leg.drive(c.native[stamp(107)], True, False)
    assert c.owner._context is ctx and c.owner.state.quantity == 2 and c.owner.add_sent
    assert not c.owner.queued_add and not c.leg.pending and not c.book.pending_opens


@pytest.mark.parametrize(('side', 'qty'), [('LONG', 1), ('SHORT', 2)])
def test_losing_add_waits_for_next_completed_minute_then_reduces_only_actual_receipt(side, qty):
    c = case(side)
    continuation(c)
    opening_receipt(c, qty=qty, n=107)
    assert not c.leg.pending and c.owner.state.quantity == 2 + qty and c.owner.basis_bars == 2
    c.leg.manager.minutes[KEY, stamp(108)] = Study().point(108, 100 + 8 * c.sign)
    c.leg.drive(NS(end=stamp(108), session=c.leg.packet.sessions[0], close=D(100 + 8*c.sign)), True, False)
    obligation = c.book.pending_exits[KEY]
    assert obligation.reasons == (execution.holding.ADD_LOSS,) and obligation.quantity == qty
    assert c.owner.pending == obligation and c.leg.pending['role'] == 'REDUCE'
    assert c.owner.state.quantity == 2 + qty and c.policy.managed[-1]['target_quantity'] == 2


def test_revoked_add_never_cancels_the_replacement_risk_exit():
    c = case()
    continuation(c)
    attempt = c.leg.pending
    child = dict(position_effect='OPEN', filled=0)
    c.leg.orders[1] = NS(is_final=lambda: False), child, attempt
    c.book.pending_opens.clear()
    c.book.pending_exits[KEY] = NS(intent_id='protection')
    c.leg.pending = dict(decision='protection')
    c.leg.guard(stamp(107))
    assert c.leg.pending['decision'] == c.book.pending_exits[KEY].intent_id
    assert len(c.cancelled) == 1 and child['candidate_guard'] == 'ADD_REVOKED'
    assert c.owner.queued_add is None and c.owner.state.quantity == 2


@pytest.mark.parametrize(('arm', 'close', 'exit_due'), [
    ('rules', 105, False), ('tempo', 105, True), ('tempo', 106, False)])
def test_eight_bar_control_runs_only_on_nonprofitable_original_basis(arm, close, exit_due):
    c = case(arm=arm)
    opening_receipt(c)
    sample = Study()
    for number in range(1, 9):
        n = 75 + number * 15
        value = close if number == 8 else 105
        row = c.owner.physical.data['15m'][n // 15]
        row.update(close=str(value), low='99', high='107', ema='101')
        c.leg.manager.minutes[KEY, stamp(n)] = sample.point(n, value)
        c.leg.drive(NS(end=stamp(n), session=c.leg.packet.sessions[0], close=D(value)), True, False)
        assert c.policy.managed[-1]['basis_bars'] == number
        if number < 8:
            assert not c.leg.pending
    assert bool(c.leg.pending) is exit_due
    if exit_due:
        assert c.owner.pending.reasons == ('NO_CONTINUATION_EIGHT',)
        assert c.leg.pending['role'] == 'CLEAR' and c.owner.pending.quantity == 2
    if close > 105:
        assert c.owner.state.period.active_frequency == '30m' and c.owner.basis_bars == 0


@pytest.mark.parametrize('added', [False, True])
@pytest.mark.parametrize('field', ['ema', 'source', 'confirmed_at'])
def test_guard_pins_each_signal_at_queue_time(added, field):
    c = case()
    n = 107 if added else 77
    if added:
        continuation(c)
    bar = c.owner.physical.data['15m'][(n - 2) // 15]
    changed = {'ema': '99', 'source': 'different',
               'confirmed_at': (stamp(n - 1) + timedelta(seconds=30)).isoformat()}
    bar[field] = changed[field]
    with pytest.raises(ValueError, match='CANDIDATE_CLOCK'):
        order(c, n, 109)


def test_rejected_trial_leaves_no_context_and_next_day_receipt_is_never_accepted():
    c = case(light=True, minimum=2)
    assert c.owner.entry_context is None
    c = case()
    c.owner._context = replace(c.owner._context, day=DAY - timedelta(days=1))
    with pytest.raises(ValueError, match='ENTRY_ANCHOR'):
        c.owner.receive(NS(action='OPEN', decision_id=c.leg.pending['decision'],
                           fill_at=stamp(77), trading_day=DAY))
