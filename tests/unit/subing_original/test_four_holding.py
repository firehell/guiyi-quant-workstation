"""Tactical callbacks and receipt checks only. No matching or market data access."""
from dataclasses import replace
from datetime import timedelta
from functools import partial
from types import SimpleNamespace as NS

import pytest

from guiyi_quant.subing_original.account import SubmitExit
from scripts.research import subing_four_holding as policy
from tests.unit.subing_original.test_course_holding import DAY, KEY, START
from tests.unit.subing_original.test_entrylab_holding import bars_for, receipt
from tests.unit.subing_original.test_relearn_execution import case, order, stamp
from tests.unit.subing_original.test_relearn_holding import minute, setup


def trial(kind=policy.Manager, *, counter=False, freq='15m', tactical=True):
    p = setup(freq=freq, opened=False, counter=counter, light=True)
    p.m = p.managers[KEY] = kind(p.physical[KEY], p.book, p.managed, 'daily', p.m.points)
    p.m.trials = frozenset([START]) if tactical else frozenset()
    p.m.entry_context = p.context
    p.m.queue(p.intent)
    fill = p.book.round_legs[KEY][0]
    p.book.round_legs[KEY][0] = replace(fill, quantity=1)
    pos = p.book.positions[KEY]
    pos.lots[0] = replace(pos.lots[0], quantity=1)
    p.m.receive(p.book.round_legs[KEY][0])
    return p


def report(p):
    body = receipt(p)
    app = body['applications'][0]
    app.update(light=True, side='LONG', source='physical', day=DAY.isoformat())
    body['native_fills'][0].update(trading_day=app['day'])
    event = dict(app, action='OPEN', path='TACTICAL', facts={'upper': {'1d': {'against': app['counter']}}})
    return dict(body, filters=[event], attempts=[])


def test_losing_clock_path_cannot_control_the_winner():
    body = report(trial())
    event, = body['filters']
    ordinary = dict(event, frequency='60m', path='FAR')
    assert policy._trials([ordinary, event], [ordinary]) == {}
    assert policy._trials([ordinary, event], [event]) == {(KEY, START): event}
    for fields in (dict(light=False), dict(counter=True)):
        with pytest.raises(ValueError, match='TACTICAL_SELECTION'):
            policy._trials([event], [dict(event, **fields)])


@pytest.mark.parametrize('arm', ['core', 'local', 'probe', 'trail', 'hour', 'plain60'])
def test_build_keeps_selected_schema_and_wraps_only_trial_leg(monkeypatch, arm):
    p = trial()
    body = report(p)
    event, = body['filters']
    if arm == 'core':
        event.update(path='TREND')
    selected = {START: dict(body['applications'][0])}
    leg = NS(contract=KEY, guard=lambda at: None)
    run = NS(policy=NS(managers={}, book=p.book, managed=p.managed), legs=[leg])
    monkeypatch.setattr(policy.lab, 'build', lambda *args: run)
    assert policy.build((p.physical,), {KEY: p.m.points}, {'arm': arm}, [event], selected) is run
    manager = run.policy.managers[KEY]
    assert isinstance(manager, policy.lab.Trail) == (arm in ('trail', 'hour'))
    assert isinstance(leg.guard, partial) == bool(manager.trials) == (arm != 'core')
    assert list(selected.values()) == body['applications']


@pytest.mark.parametrize('counter,price,reason', [
    (False, 104, policy.TAIL), (True, 104, policy.holding.COUNTER),
    (False, 99, policy.holding.base.timing.TAIL_REASON)])
def test_deadline_keeps_old_risk_priority_and_never_implies_a_fill(counter, price, reason):
    p = trial(counter=counter)
    assert not minute(p, 349, price)
    clear = minute(p, 350, price)
    assert clear.action == 'CLEAR' and clear.reasons == (reason,) and clear.confirmed_at > stamp(350)
    p.book.apply(SubmitExit(clear))
    assert not minute(p, 351, price) and p.m.state.quantity == 1 and p.m.pending == clear
    assert p.managed[-1]['counter'] is counter
    counts = policy.verify(report(p), bars_for(p), 'probe')
    assert counts['tactical_open'] == 1 and counts['tactical_tail'] == int(reason == policy.TAIL)


def test_tactical_does_not_displace_a_hard_exit_or_modify_non_tactical_light_trades():
    p = trial()
    p.step(15, low='84', close='85')
    assert not minute(p, 350, 104) and p.m.pending.reasons == (policy.holding.base.p9.REASON,)
    p = trial(tactical=False)
    for n in range(15, 91, 15):
        p.step(n)
    assert p.managed[-1]['handover'] and not minute(p, 350, 104)


@pytest.mark.parametrize('arm,kind,width', [
    ('probe', policy.Manager, 15), ('trail', policy.Trail, 15), ('hour', policy.Trail, 60)])
def test_keep_protection_without_tactical_handover(arm, kind, width):
    p = trial(kind, freq=f'{width}m')
    for n in range(width, 350, width):
        p.step(n, close='105')
    assert not any(r['handover'] or r.get('checkpoint', {}).get('intent') for r in p.managed)
    assert minute(p, 350, 105).reasons == (policy.TAIL,)
    body = report(p)
    counts = policy.verify(body, bars_for(p), arm)
    assert counts['locked'] == int(kind is policy.Trail)
    body['management'][0]['handover'] = {'upper': '1d'}
    with pytest.raises(ValueError, match='TACTICAL_MANAGEMENT'):
        policy.verify(body, bars_for(p), arm)


@pytest.mark.parametrize('n,opening,expected', [
    (349, 104, None), (350, 104, policy.GUARD), (351, 104, policy.GUARD),
    (350, 100, 'EMA_CROSSED_BEFORE_EXECUTION')])
def test_candidate_deadline_runs_after_existing_refusals(n, opening, expected):
    c = case(light=True)
    leg = c.leg
    c.owner.trials = frozenset([stamp(75)])
    c.native[stamp(n)] = NS(**dict(vars(c.native[stamp(77)]), end=stamp(n)))
    leg.manager.minutes[KEY, stamp(n)] = leg.manager.minutes[KEY, stamp(77)]
    leg.guard = partial(policy._guard, leg, leg.guard)
    child = order(c, n, opening)
    assert child.get('candidate_guard') == expected
    assert len(c.cancelled) == int(bool(expected))


def test_guarded_order_is_not_a_trade_and_missing_or_late_protection_fails():
    body = report(trial())
    candidate = dict(candidate_guard=policy.GUARD, quantity=1, filled=0, candidate_bar_end=stamp(350).isoformat())
    attempt = dict(contract=KEY, role='OPEN', signal_bar_end=START.isoformat(), orders=[candidate])
    result = policy.verify(dict(body, attempts=[attempt], native_fills=[]), {}, 'probe')
    assert result['tactical_guard'] == 1 and result['tactical_open'] == 0
    with pytest.raises(ValueError, match='TACTICAL_MISSING_CLEAR'):
        policy.verify(body, {}, 'probe')
    body['native_fills'][0]['native_fill_at'] = stamp(350).isoformat()
    with pytest.raises(ValueError, match='TACTICAL_OPEN'):
        policy.verify(body, {}, 'probe')
    p = trial()
    minute(p, 350, 105)
    body = report(p)
    body['native_fills'].append(dict(contract=KEY, position_effect='CLOSE', quantity=1,
                                     native_fill_at=stamp(721).isoformat(),
                                     trading_day=(DAY + timedelta(days=1)).isoformat()))
    assert policy.verify(body, {}, 'probe')['tactical_overnight'] == 1
