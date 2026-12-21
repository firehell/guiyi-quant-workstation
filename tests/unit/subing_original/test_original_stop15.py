from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest

from guiyi_quant import subing_original_stop15 as audit
from guiyi_quant.subing_original.account import Fill
from tests.unit.subing_original.test_discipline import ACCOUNT, DAY, MIN, NIGHT, event, qualified, rules


def episode(n, reason='RESEARCH_EXPLICIT_PRICE_STOP', gross=-10):
    def leg(i, action, qty, value):
        at = NIGHT + MIN * (4 * n + i)
        return Fill(f'{ACCOUNT}:fill:{4*n+i}', f'{action}{n}', 'JM2605', 'LONG', action, qty,
                    Decimal(100), Decimal(1), 'fixture', Decimal(value), at, at, DAY, 'source', 'exec', 'fee')

    legs = (leg(1, 'OPEN', 4, 0), leg(2, 'REDUCE', 1, 0), leg(3, 'CLEAR', 3, gross))
    return legs, audit.closed_round(legs, terminal_position=f'OPEN{n}', reasons=(reason,))


def test_explicit_stops_are_not_a_proxy_for_negative_net():
    state = audit.Count()
    for i in range(3):
        _, item = episode(i, 'ACTIVE_BASIS_EMA21', 2)
        state = audit.count(state, item)
        assert audit.count(state, item) == state
    assert (state.net_losses, state.price_stops, state.technical_min, state.technical_max) == (3, 0, 0, 3)
    assert state.pauses == ()
    for i in range(3, 6):
        state = audit.count(state, episode(i, gross=4)[1])
    assert state.net_losses == 0 and state.price_stops == state.technical_min == 3
    assert state.pauses == (state.last,)
    after = audit.count(state, episode(6, 'RESEARCH_DAY_LOSS_LIMIT')[1])
    assert after.technical_max == 0 and after.pauses == state.pauses


def test_no_partial_double_charge_or_cross_episode_reuse():
    legs, item = episode(0)
    for broken in (legs[:-1], legs + legs[-1:], legs[:2] + (replace(legs[-1], quantity=1),),
                   legs[:2] + (replace(legs[-1], contract='JM2609'),),
                   (legs[0], replace(legs[-1], fill_id='early', quantity=1), replace(legs[1], decision_id='CLEAR0'),
                    replace(legs[-1], quantity=2))):
        with pytest.raises(ValueError):
            audit.closed_round(broken, terminal_position='OPEN0', reasons=('RESEARCH_EXPLICIT_PRICE_STOP',))
    state = audit.count(audit.count(audit.Count(), item), episode(1)[1])
    for invalid in (item, replace(episode(2)[1], fill_ids=item.fill_ids), replace(episode(2)[1], contract='AU2605')):
        with pytest.raises(ValueError):
            audit.count(state, invalid)


def test_third_stop_requires_bound_account_new_session_and_new_qualified_signal():
    state = audit.Count()
    for i in range(3):
        state = audit.count(state, episode(i)[1])
    halted = rules.advance(rules.initial_state(ACCOUNT), qualified(event(offset=11), trigger=True))
    day = DAY + timedelta(days=1)
    fresh = qualified(event(clock=NIGHT + timedelta(days=1), day=day, offset=3))
    result = rules.advance(halted.state, fresh)
    proof = dict(signal_day=day, signal_at=fresh.at - MIN, signal_source=fresh.entry.source_identity)
    assert audit.recovery_check(state, result, **proof) == 'FRESH_ENTRY_RECHECK_ONLY'
    assert audit.recovery_check(state, halted, **proof) == 'KEEP_PAUSED'
    for diff in (dict(signal_at=NIGHT + 12 * MIN), dict(signal_at=fresh.at + MIN),
                 dict(signal_day=DAY), dict(signal_source='stale')):
        assert audit.recovery_check(state, result, **(proof | diff)) == 'KEEP_PAUSED'
    for bad in (replace(state, pauses=(), day_pauses=()), replace(state, fill_ids=frozenset({'other:fill:1'}))):
        assert audit.recovery_check(bad, result, **proof) == 'KEEP_PAUSED'
    for tick in (replace(fresh, entry=replace(fresh.entry, independently_qualified=None)),
                 replace(fresh, ledger=replace(fresh.ledger, quantity=1, pending_exits=('clear',)))):
        assert audit.recovery_check(state, rules.advance(halted.state, tick), **proof) == 'KEEP_PAUSED'


def test_same_trading_day_independent_of_stops_and_counterfactual_fees():
    state = audit.Count()
    for n in range(3):
        state = audit.count(state, episode(n, 'ACTIVE_BASIS_EMA21')[1])
    assert state.technical_min == 0 and state.day_pauses == (state.last,)
    assert state.day_net == state.day_gross == 3 and not state.pauses
    for same in (True, False):
        step = timedelta(days=int(not same))
        own = episode(3, 'ACTIVE_BASIS_EMA21', gross=0)[1]
        next_state = audit.count(state, replace(own, day=DAY + step, at=own.at + step))
        assert next_state.day_pauses == state.day_pauses
        assert next_state.day_net == (4 if same else 1) and next_state.day_gross == 0
    with pytest.raises(ValueError):
        audit.day_losses(DAY, 2, DAY - timedelta(days=1), Decimal(-1))
