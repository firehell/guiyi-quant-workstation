"""Small, causal decision and callback checks. These never run a matching engine."""
from copy import deepcopy
from datetime import timedelta
from decimal import Decimal as D
import json
from types import SimpleNamespace as NS

import pytest

from scripts.research import subing_evolve_management as policy
from tests.unit.subing_original.test_course_holding import KEY, MINUTE, START, Study
from tests.unit.subing_original.test_relearn_add import setup_case
from tests.unit.subing_original.test_relearn_execution import (
    case, continuation, opening_receipt, order, stamp,
)
from tests.unit.subing_original.test_relearn_holding import setup


def held(manager, side='LONG', freq='15m', **context):
    p = setup(side, freq, opened=False, **context)
    p.m = p.managers[KEY] = manager(p.physical[KEY], p.book, p.managed, 'daily', p.m.points)
    p.m.entry_context = p.context
    p.m.queue(p.intent)
    p.m.receive(p.book.round_legs[KEY][0])
    return p


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
def test_floor_uses_completed_close_at_entry_range_and_fires_only_on_a_later_close(side):
    p = held(policy.Protect, side)
    p.step(15)
    assert p.m.trail is None and 'profit_floor' not in p.managed[-1]
    p.step(30, close=str(100 + p.sign * 5))
    row = p.managed[-1]
    assert row['status'] == 'HOLD' and row['profit_floor']['target'] == '5'
    assert D(row['profit_floor']['fill_mean']) == p.m.trail == 100
    assert row['profit_floor']['through'] == row['at']
    p.step(45, close='100')
    assert p.m.pending.reasons == ('TRAILING_CLOSE',)
    assert p.m.state.quantity == 4 and 'profit_floor' not in p.managed[-1]


def test_floor_never_loosens_or_overrides_hard_protection_or_uses_unknown_width():
    p = held(policy.Protect, target=None)
    p.step(15, close='108')
    assert not p.m.trail and not p.m.pending
    p = held(policy.Protect)
    p.m.trail = D(103)
    p.step(15, close='107')
    assert p.m.trail == 103 and 'profit_floor' not in p.managed[-1]
    p.step(30, close='85', low='84')
    assert p.m.pending.reasons == (policy.holding.base.p9.REASON,)


def evidence(p):
    first = p.book.round_legs[KEY][0]
    app = dict(contract=KEY, at=START.isoformat(), frequency=p.intent.frequency, status='QUEUED',
               counter=p.context['counter'])
    fill = dict(contract=KEY, direction=first.side, position_effect='OPEN', signal_bar_end=app['at'],
                native_fill_at=first.fill_at.isoformat(), quantity=first.quantity)
    return dict(applications=[app], management=p.managed, native_fills=[fill])


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
def test_three_actual_safe_closes_handover_keeps_account_clock_and_strict_prior_upper(side):
    p = held(policy.Early, side)
    p.physical[KEY].data['30m'][2].update(dif=str(-p.sign))  # unseen at 45
    for n in (15, 30):
        p.step(n)
        assert p.m.state.period.active_frequency == '15m'
    p.step(45)
    row = p.managed[-1]
    assert row['safe'] == row['basis_bars'] == 3
    assert row['status'] == 'HANDOVER' and row['handover']['upper_end'] == stamp(30).isoformat()
    assert p.m.state.period.active_frequency == '30m'
    assert p.m.state.period == p.book.management_period(KEY)
    assert p.m.state.period.active_since > stamp(45) and p.m.safe == 0
    assert policy.verify_early(evidence(p)) == 1
    p.step(90)
    assert p.managed[-1]['frequency'] == '30m' and p.managed[-1]['basis_bars'] == 1
    assert policy.verify_early(evidence(p)) == 1


@pytest.mark.parametrize('reason', ('adverse', 'late', 'before_fill', 'counter', 'flat', 'reduce', 'hard'))
def test_early_never_disposes_of_old_protection_or_borrows_a_future_upper(reason):
    p = held(policy.Early, counter=reason == 'counter')
    if reason == 'adverse':
        p.physical[KEY].data['30m'][1]['dif'] = '-1'
    if reason == 'late':
        p.physical[KEY].data['30m'][1]['confirmed_at'] = stamp(45).isoformat()
    if reason == 'before_fill':
        p.physical[KEY].ends['30m'][1] = stamp(1)
        p.physical[KEY].data['30m'][1].update(bar_end=stamp(1).isoformat(), confirmed_at=stamp(1).isoformat())
    p.step(15)
    p.step(30)
    p.step(45, **dict(flat=dict(close='100'), reduce=dict(dif='-1'),
                      hard=dict(close='85', low='84')).get(reason, {}))
    assert p.m.state.period.active_frequency == '15m'
    if reason in ('reduce', 'hard'):
        assert p.m.pending.action == ('REDUCE' if reason == 'reduce' else 'CLEAR')
    assert policy.verify_early(evidence(p)) == 0


def test_six_close_transfer_retains_original_evidence_when_upper_only_then_supports():
    p = held(policy.Early)
    p.physical[KEY].data['30m'][1]['dif'] = '-1'
    p.physical[KEY].data['30m'][2]['confirmed_at'] = stamp(75).isoformat()
    for n in range(15, 91, 15):
        p.step(n)
    row = p.managed[-1]
    assert row['status'] == 'HANDOVER' and row['safe'] == 6 and 'early' not in row['handover']
    assert policy.verify_early(evidence(p)) == 0


@pytest.mark.parametrize('corrupt', ('safe', 'earlier', 'clock', 'basis', 'position', 'slope', 'counter', 'evidence'))
def test_tampered_handover_cannot_be_counted(corrupt):
    p = held(policy.Early)
    for n in (15, 30, 45):
        p.step(n)
    data = evidence(p)
    row = p.managed[-1]
    detail = row['handover']['early']
    if corrupt == 'safe':
        row['safe'] = 2
    if corrupt == 'earlier':
        p.managed[0]['safe'] = 0
    if corrupt == 'clock':
        detail['known_at'] = row['at']
    if corrupt == 'basis':
        detail['basis_since'] = START.isoformat()
    if corrupt == 'position':
        data['native_fills'][0]['quantity'] = 1
    if corrupt == 'slope':
        detail['previous_ema'] = detail['ema']
    if corrupt == 'counter':
        data['applications'][0]['counter'] = True
    if corrupt == 'evidence':
        del row['handover']['early']
    with pytest.raises(ValueError, match='EARLY_'):
        policy.verify_early(data)


def setup_break(side='LONG'):
    args, _, rows = setup_case(side)
    p, marks, key, freq, first, at, signal = args
    for r in rows[:7]:
        r['trading_day'] = str(first.trading_day - timedelta(days=1))
        marks[key, policy.AT(r['bar_end'])].execution.bar.trading_day = first.trading_day - timedelta(days=1)
    rows[8]['low' if side == 'LONG' else 'high'] = '103' if side == 'LONG' else '117'
    return args, rows


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
def test_same_contract_prior_four_can_cross_days_while_held_setup_stays_intraday(side):
    args, rows = setup_break(side)
    assert policy.add.confirm(*args)['reason'] == 'NO_FIRST_BREAK'
    r = policy.confirm(*args)
    assert r['allow'] and r['breakout']['references'] == [x['source'] for x in rows[3:7]]
    assert r['pullback']['touch'] and r['pullback']['retreat']
    assert policy.AT(r['breakout']['at']) < args[4].fill_at < policy.AT(r['pullback']['at']) < args[5]
    assert r['rebreak']['oi'] == '1009' and r['rebreak']['previous_oi'] == '1008'
    assert r == json.loads(json.dumps(r))
    args[0].ends['15m'].append(args[5] + 15 * MINUTE)
    rows.append(dict(rows[-1], close='0', phase='WARMUP'))
    assert r == policy.confirm(*args)


@pytest.mark.parametrize('bad', ('epoch', 'phase', 'completed', 'known', 'missing', 'contract', 'rank', 'day'))
def test_no_substitution_for_unproven_cross_day_reference(bad):
    args, rows = setup_break()
    r = rows[3]
    key = args[2], policy.AT(r['bar_end'])
    minute = args[1][key]
    if bad == 'epoch':
        r['epoch'] += 1
    if bad == 'phase':
        r['phase'] = 'WARMUP'
    if bad == 'completed':
        r['completed'] = False
    if bad == 'known':
        r['confirmed_at'] = rows[4]['bar_end']
    if bad == 'missing':
        del args[1][key]
    if bad == 'contract':
        minute.execution.bar.physical_contract = 'JM2610'
    if bad == 'rank':
        minute.active_rank1 = False
    if bad == 'day':
        minute.execution.bar.trading_day += timedelta(days=1)
    assert policy.confirm(*args)['reason'] == 'UNVERIFIED_ENDPOINT'


@pytest.mark.parametrize('bad,reason', [
    ('first', 'FIRST_FILL'), ('origin', 'ORIGIN_BROKEN'), ('level', 'LEVEL_LOST'),
    ('retrace', 'NO_HELD_PULLBACK'), ('same', 'NO_DAY_BREAK'), ('volume', 'VOLUME_NOT_UP'),
    ('oi', 'OI_NOT_UP'), ('missing', 'OI_MISSING'), ('macd', 'MACD_INTERRUPTED'), ('slope', 'EMA_SLOPE'),
])
def test_broken_setup_or_absent_rebreak_evidence_rejects_the_add(bad, reason):
    args, rows = setup_break()
    current = args[1][args[2], args[5]].execution.bar
    prior = args[1][args[2], policy.AT(rows[8]['bar_end'])].execution.bar
    if bad == 'first':
        args[4].contract = 'JM2610'
    if bad == 'origin':
        rows[8]['low'] = '97'
    if bad == 'level':
        rows[8].update(close='102', low='101')
        prior.close = D(102)
    if bad == 'retrace':
        rows[8].update(close='106', high='107', low='104')
        prior.close = D(106)
    if bad == 'same':
        rows[9]['close'] = '107'
        current.close = D(107)
    if bad == 'volume':
        rows[9]['volume'] = rows[8]['volume']
    if bad == 'oi':
        current.open_interest = D(1008)
    if bad == 'missing':
        prior.open_interest = None
    if bad == 'macd':
        rows[8]['dif'] = '0'
    if bad == 'slope':
        rows[9]['ema'] = rows[8]['ema']
    assert policy.confirm(*args)['reason'] == reason


def trial(side='LONG', **options):
    """Reuse controlled physical data with a fresh native policy, callback and book."""
    c = case(side, **options)
    old = c.leg
    specs = [(old.config, old.packet, old.costs)]
    selected = old.manager.schedule
    c.policy = policy.Policy('fixture', specs, c.policy.physical, selected, 1, c.policy.points, 'add')
    c.owner, c.book = c.policy.managers[KEY], c.policy.book
    c.leg = object.__new__(policy.Run.leg_type)
    c.leg.__dict__.update(old.__dict__, orders={}, attempts=[], pending=None)
    minutes = deepcopy(old.manager.minutes)
    for n in (15, 30, 45):
        minutes[KEY, stamp(n)] = Study().point(n, 100)
    rows = c.owner.physical.data['15m']
    rows[6]['low' if side == 'LONG' else 'high'] = '102' if side == 'LONG' else '98'
    c.leg.manager = NS(policy=c.policy, schedule=selected, changed_at=None, minutes=minutes,
                       identity='fixture', applications=[], equity=[])
    c.leg.drive(c.native[stamp(75)], True, False)
    return c


@pytest.mark.parametrize('side', ('LONG', 'SHORT'))
def test_held_retest_without_ema_touch_may_queue_only_once_and_guard_at_execution(side):
    c = trial(side)
    continuation(c)
    row, = c.policy.add_checks
    assert row['allow'] and row['prior_reason'] == 'NO_HELD_PULLBACK'
    assert c.leg.pending['add_to'] == c.owner._context.position_id and c.owner.add_sent
    assert c.owner.state.quantity == 2
    child = order(c, 107, 100 + c.sign * 4)
    assert child['candidate_guard'] == 'ADD_NOT_PROFITABLE'


def test_add_requires_receipts_before_changing_quantity_and_keeps_light_and_counter_vetoes():
    c = trial()
    continuation(c)
    opening_receipt(c, n=107)
    assert c.owner.state.quantity == 4 and c.owner._addition.price == 109
    for options, reason in ((dict(light=True), 'LIGHT'), (dict(counter=True), 'COUNTER')):
        c = trial(**options)
        continuation(c)
        assert c.policy.add_checks[-1]['reason'] == reason and not c.leg.pending
    c = trial()
    continuation(c, qty=1)
    assert not c.policy.add_checks and not c.leg.pending
