"""Carry experiments at management callbacks only. No matching engine or chart labels."""
from dataclasses import replace
from decimal import Decimal as D
from functools import partial
from types import SimpleNamespace as NS

import pytest

from scripts.research import subing_carry_holding as policy
from tests.unit.subing_original.test_course_holding import DAY, KEY, START
from tests.unit.subing_original.test_relearn_execution import stamp
from tests.unit.subing_original.test_relearn_holding import minute, setup


def signal(path, side='LONG', freq='15m', light=True):
    return dict(contract=KEY, at=START.isoformat(), frequency=freq, side=side, source='physical',
                action='OPEN', path=path, day=DAY.isoformat(), light=light, counter=False,
                facts={'upper': {'1d': {'against': False}}})


def test_routes_use_only_approved_clock_winner_not_size_or_last_candidate():
    chosen = signal('TREND')
    events = [chosen, dict(chosen, path='TACTICAL', frequency='30m'),
              dict(chosen, path='FAR', source='other'), dict(chosen, path='TACTICAL', side='SHORT'),
              dict(chosen, path='FAR', contract='RB2610'), dict(chosen, path='TACTICAL', action='SKIP')]
    assert policy.routes(events, {START: dict(chosen, path='FAR')}) == {KEY: {START: 'TREND'}}
    assert policy.routes(events, {START: events[1]}) == {KEY: {START: 'TACTICAL'}}
    assert policy.routes(events, {}) == {}


@pytest.mark.parametrize('path,light', [('FAR', False), ('TACTICAL', False), ('UNKNOWN', True)])
def test_invalid_routes_fail_closed(path, light):
    event = signal(path, light=light)
    with pytest.raises(ValueError, match='CARRY_SELECTION'):
        policy.routes([event], {START: event})


def test_winner_clock_size_and_trial_set_must_agree(monkeypatch):
    event = signal('TACTICAL')
    for at, selected in ((stamp(1), event), (START, dict(event, light=False))):
        with pytest.raises(ValueError, match='CARRY_SELECTION'):
            policy.routes([event], {at: selected})
    p = setup()
    p.m.trials = frozenset()
    monkeypatch.setattr(policy.parent, 'build', lambda *args: NS(policy=p))
    with pytest.raises(ValueError, match='CARRY_TRIAL'):
        policy.build((p.physical,), {KEY: p.m.points}, {'arm': 'short_time'}, [event], {START: event})
    with pytest.raises(ValueError, match='CARRY_ARM'):
        policy.build((), {}, {'arm': 'unknown'}, [], {})


@pytest.fixture
def position(monkeypatch):
    def build(arm, path, side='LONG', freq='15m', *, light=None, target='5'):
        light = path != 'TREND' if light is None else light
        p = setup(side, freq, light=light, opened=False, target=target)
        event = signal(path, side, freq, light)
        leg = NS(contract=KEY, guard=lambda at: None)
        run = NS(policy=p, legs=[leg])
        monkeypatch.setattr(policy.parent.lab, 'build', lambda *args: run)
        assert policy.build((p.physical,), {KEY: p.m.points}, {'arm': arm}, [event], {START: event}) is run
        p.m = p.managers[KEY]
        assert p.m.paths == {START: path} and p.m.arm == arm
        assert p.m.trials == ({START} if path == 'TACTICAL' else set())
        assert isinstance(leg.guard, partial) == (path == 'TACTICAL')
        p.m.entry_context = p.context
        p.m.queue(p.intent)
        if light:
            legs = p.book.round_legs[KEY]
            lots = p.book.positions[KEY].lots
            legs[0], lots[0] = replace(legs[0], quantity=1), replace(lots[0], quantity=1)
        p.m.receive(p.book.round_legs[KEY][0])
        return p

    return build


@pytest.mark.parametrize('arm,path,count,reason', [
    ('short_time', 'TACTICAL', 3, policy.SHORT_STOP), ('trend_time', 'TREND', 5, policy.TREND_STOP)])
@pytest.mark.parametrize('side,width', [('LONG', 15), ('SHORT', 30)])
@pytest.mark.parametrize('edge', [-1, 0, 1])
def test_exact_completed_bar_only_and_no_exit_fill(position, arm, path, count, reason, side, width, edge):
    p = position(arm, path, side, f'{width}m')
    for number in range(1, count):
        p.step(number * width, close='100')
        assert p.m.basis_bars == number and not p.m.pending
    p.step(count * width, close=str(100 + p.sign * edge))
    if edge > 0:
        assert not p.m.pending
        p.step((count + 1) * width, close='100')
        assert not p.m.pending
    else:
        order = p.m.pending
        assert order.action == 'CLEAR' and order.reasons == (reason,)
        assert order.confirmed_at > stamp(count * width)
        assert order.quantity == p.m.state.quantity == (1 if path == 'TACTICAL' else 4)


@pytest.mark.parametrize('arm,path', [('short_time', 'TREND'), ('short_time', 'FAR'),
                                      ('trend_time', 'TACTICAL'), ('trend_time', 'FAR')])
def test_light_positions_keep_their_own_route(position, arm, path):
    p = position(arm, path, light=True)
    for n in range(15, 76, 15):
        p.step(n, close='100')
        assert not p.m.pending


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_warning_requires_first_strict_close_not_touch_or_wick(position, side):
    p = position('short_warn', 'TACTICAL', side)
    key = 'low' if side == 'LONG' else 'high'
    p.physical[KEY].data['15m'][0][key] = '100'
    p.step(15, close='100', **{key: str(100 - p.sign)})
    assert not p.m.pending and p.m.episode.breaks == 0
    p.step(30, close=str(100 - 2 * p.sign))
    assert p.m.episode.breaks == 1 and p.m.pending.reasons == (policy.WARNING,)
    assert p.m.pending.quantity == p.m.state.quantity == 1 and p.m.pending.confirmed_at > stamp(30)
    assert not minute(p, 350, 104) and p.m.pending.reasons == (policy.WARNING,)


@pytest.mark.parametrize('path,breaks', [('TREND', 0), ('FAR', 0), ('TACTICAL', 1)])
def test_warning_is_neither_repeated_nor_applied_to_other_one_lot_positions(position, path, breaks):
    p = position('short_warn', path, light=True)
    p.m.episode.breaks = breaks
    p.physical[KEY].data['15m'][0]['low'] = '100'
    p.step(15, close='99')
    assert p.m.episode.breaks == breaks + 1 and not p.m.pending


def test_warning_rejects_non_prior_extreme_evidence(position):
    p = position('short_warn', 'TACTICAL')
    p.physical[KEY].data['15m'][0]['confirmed_at'] = stamp(15).isoformat()
    assert p.physical[KEY].pair('15m', stamp(15)) is None
    with pytest.raises(ValueError, match='^SUBING_COURSE_PERIOD$'):
        p.step(15)
    assert not p.m.pending


def test_short_warning_cannot_clear_a_misrouted_multi_lot_trade(position):
    p = position('short_warn', 'TREND')
    p.m.paths[START] = 'TACTICAL'
    with pytest.raises(ValueError, match='CARRY_EXTREME'):
        p.step(15)
    assert p.m.state.quantity == 4 and not p.m.pending


def test_existing_hard_protection_and_pending_reduction_take_priority(position):
    p = position('short_warn', 'TACTICAL')
    p.step(15, close='85', low='84')
    assert p.m.pending.reasons == (policy.parent.holding.base.p9.REASON,)
    p = position('short_warn', 'TACTICAL')
    p.physical[KEY].data['15m'][0]['low'] = '100'
    p.step(15, close='96')
    assert p.m.pending.reasons == (policy.parent.holding.base.b19.B19,)
    p = position('trend_time', 'TREND')
    for n in (15, 30, 45):
        p.step(n)
    p.step(60, dif='-1')
    reduction = p.m.pending
    assert reduction.action == 'REDUCE'
    p.step(75, close='100')
    assert p.m.pending == reduction and p.m.state.quantity == 4


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_floor_mro_raises_only_at_target_then_exits_on_subsequent_close(position, side):
    p = position('trend_floor', 'TREND', side, light=True)
    p.step(15)
    assert p.m.trail is None
    p.step(30, close=str(100 + 5 * p.sign))
    row = p.managed[-1]
    assert p.m.trail == D(row['profit_floor']['fill_mean']) == 100
    assert row['profit_floor']['through'] == stamp(30).isoformat() and not p.m.pending
    p.step(45, close='100')
    assert p.m.pending.reasons == ('TRAILING_CLOSE',) and p.m.state.quantity == 1


def test_floor_cannot_loosen_existing_protection_or_replace_missing_target(position):
    p = position('trend_floor', 'TREND')
    p.m.trail = D(103)
    p.step(15, close='105')
    assert p.m.trail == 103 and 'profit_floor' not in p.managed[-1]
    p.step(30, close='85', low='84')
    assert p.m.pending.reasons == (policy.parent.holding.base.p9.REASON,)
    p = position('trend_floor', 'TREND', target=None)
    p.step(15, close='108')
    assert p.m.trail is None and not p.m.pending


@pytest.mark.parametrize('arm', policy.ARMS)
def test_tactical_tail_and_local_management_survive_all_mixins(position, arm):
    p = position(arm, 'TACTICAL')
    for n in range(15, 91, 15):
        p.step(n, close='105')
        assert not p.managed[-1]['handover'] and p.m.trail is None
    assert not minute(p, 349, 105)
    assert minute(p, 350, 105).reasons == (policy.parent.TAIL,)


@pytest.mark.parametrize('arm,path,expected', [('trend_local', 'TREND', False), ('trend_local', 'FAR', True),
                                              ('trend_early', 'FAR', True), ('trend_floor', 'FAR', True)])
def test_only_trend_route_changes_handover_or_floor(position, arm, path, expected):
    p = position(arm, path, light=True)
    for n in range(15, 91, 15):
        p.step(n, close='105')
        assert p.m.trail is None and bool(p.managed[-1]['handover']) == (expected and n == 90)
    assert p.m.state.period.active_frequency == ('30m' if expected else '15m')
    assert not minute(p, 350, 105)


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_early_requires_three_closes_and_strict_prior_upper(position, side):
    p = position('trend_early', 'TREND', side)
    p.physical[KEY].data['30m'][2]['dif'] = str(-p.sign)
    for n in (15, 30):
        p.step(n)
        assert p.m.state.period.active_frequency == '15m'
    p.step(45)
    transfer = p.managed[-1]['handover']
    assert transfer['upper_end'] == stamp(30).isoformat() and 'early' in transfer
    assert p.m.state.period == p.book.management_period(KEY)
    assert p.m.state.period.active_since > stamp(45) and p.m.state.period.active_frequency == '30m'
    assert p.m.basis_bars == p.m.safe == 0


@pytest.mark.parametrize('block', ['same_clock', 'adverse', 'flat', 'pending'])
def test_early_keeps_upper_clock_and_local_exit_vetoes(position, block):
    p = position('trend_early', 'TREND')
    upper = p.physical[KEY].data['30m'][1]
    if block == 'same_clock':
        upper['confirmed_at'] = stamp(45).isoformat()
    if block == 'adverse':
        upper['dif'] = '-1'
    p.step(15)
    p.step(30)
    p.step(45, **{'flat': {'close': '100'}, 'pending': {'dif': '-1'}}.get(block, {}))
    assert not p.managed[-1]['handover'] and p.m.state.period.active_frequency == '15m'
    assert bool(p.m.pending) == (block == 'pending')


@pytest.mark.parametrize('arm', ['trend_time', 'trend_floor'])
def test_original_entry_clock_does_not_restart_on_upper_basis(position, arm):
    p = position(arm, 'TREND')
    for n in range(15, 91, 15):
        p.step(n)
    assert p.m.state.period.active_frequency == '30m' and p.m.basis_bars == 0
    for n in (150, 180, 210, 240, 270):
        p.step(n, close='105' if n == 150 else '100')
        assert p.m.trail is None and not p.m.pending
    assert p.m.basis_bars == 5
