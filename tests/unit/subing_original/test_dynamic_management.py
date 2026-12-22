from dataclasses import replace
from decimal import Decimal as D

import pytest

from guiyi_quant.subing_original_risk22 import SizingReview
from scripts.research import subing_dynamic_management as dynamic
from tests.unit.subing_original.test_course_holding import Study, START, KEY, MINUTE


@pytest.mark.parametrize('side,sign', [('LONG', 1), ('SHORT', -1)])
def test_trail_only_after_reward_unit_and_never_loosen(side, sign):
    entry, risk = D(100), D(100 - 15 * sign)
    hints = {'recent_low': '104', 'recent_high': '96'}
    assert dynamic.tighten(side, entry, risk, None, entry + 14 * sign, hints) is None
    at = dynamic.tighten(side, entry, risk, None, entry + 15 * sign, hints)
    assert at == entry + sign * 4
    assert dynamic.tighten(side, entry, risk, at, entry + 16 * sign,
                           dict(recent_low='88', recent_high='112')) == at
    assert dynamic.protect(side, at, at, None, {}) == 'TRAILING_CLOSE'
    assert dynamic.protect(side, at, None, at, {}) == 'OPENING_PLATFORM_RETURN'
    point = dict(confirmed_divergence='TOP' if sign > 0 else 'BOTTOM')
    assert dynamic.protect(side, at, None, None, point) == 'DIVERGENCE_CROSS'


@pytest.mark.parametrize('loss,qty', [('500', 4), ('1000', 2), ('2200', 2), ('2600', None)])
def test_stage_respects_minimum_and_cap(loss, qty):
    plan = SizingReview('P6_RISK_ESTIMATED', 8, D(100), D(loss), D(loss) * 8, required_margin=D(800))
    sized = dynamic.tranche(plan, 2, D('1000000'))
    if qty is None:
        assert sized.status == 'TRADE_BUDGET'
    else:
        assert sized.target_lots == qty
        assert sized.required_margin == D(100) * qty
        assert sized.target_loss <= D(5000)


def current(side='LONG'):
    old = Study(side, qty=2)
    physical = old.physical[KEY]
    hints = dynamic.AT
    points = {freq: {hints(row['bar_end']): dict(source=row['source'], ready=True, recent_low=None,
              recent_high=None, confirmed_at=row['confirmed_at'], confirmed_divergence=None) for row in series}
              for freq, series in physical.data.items()}
    new = dynamic.Manager(physical, old.book, old.managed, 'daily', points)
    new.state = old.m.state
    old.m = old.managers[KEY] = new
    return old


def test_protection_only_from_the_following_management_close():
    study = current()
    study.step(15, close='116', high='117')
    assert study.m.trail == D(100) and study.m.pending is None
    assert study.managed[-1]['trail_next'] == '100'
    study.step(30, close='100')
    assert study.m.pending.reasons == ('TRAILING_CLOSE',)
    assert study.m.state.quantity == 2


def test_cannot_add_without_actual_confirmed_second_fill():
    study = current()
    row, = study.book.round_legs[KEY]
    at = START + 21 * MINUTE
    second = replace(row, fill_id='new', fill_at=at, bar_end=at, decision_id='add')
    with pytest.raises(ValueError, match='ADD_RECEIPT'):
        study.m.receive(second)
    study.m.queued_add = 'add'
    study.book.positions[KEY].lots.append(study.book.positions[KEY].lots[0])
    study.m.receive(second)
    assert study.m.state.quantity == 4 and study.m.state.period.active_frequency == '15m'
    with pytest.raises(ValueError, match='ADD_RECEIPT'):
        study.m.receive(second)


def test_day_loss_revokes_submitted_add_but_keeps_clear():
    from types import SimpleNamespace as Obj

    child = dict(filled=0)
    cancelled = []
    obligation = Obj(intent_id='clear')
    book = Obj(pending_exits={KEY: obligation}, pending_opens={})
    manager = Obj(queued_add='add')
    policy = Obj(staged=True, book=book, managers={KEY: manager})
    leg = object.__new__(dynamic.Leg)
    leg.contract = KEY
    leg.manager = Obj(policy=policy)
    order = Obj(is_final=lambda: False)
    leg.orders = {42: (order, child, dict(decision='add', add_to='opener'))}
    leg.pending = dict(decision='clear')
    leg.env = Obj(broker=Obj(cancel_order=cancelled.append))
    leg.guard(START)
    assert cancelled == [order] and child['candidate_guard'] == 'ADD_REVOKED'
    assert manager.queued_add is None and leg.pending['decision'] == obligation.intent_id


@pytest.mark.parametrize('side,sign', [('LONG', 1), ('SHORT', -1)])
def test_slippage_is_not_price_appreciation(monkeypatch, side, sign):
    from types import SimpleNamespace as Obj
    from app.backtest_center import plus_reconcile

    # Unslipped market is flat. The adverse fill would appear to show a profit.
    monkeypatch.setattr(dynamic.DatedLeg, 'guard', lambda *args: None)
    monkeypatch.setattr(plus_reconcile, 'candidate_quote', lambda *a, **k: (D(100+sign), None))
    monkeypatch.setattr(dynamic, 'planned_loss', lambda *args: D(10))
    cancelled = []
    day = START.date()
    request = Obj(side=side, decision_id='more', quantity=1)
    book = Obj(pending_exits={}, pending_opens={KEY: request},
               plans={'more': (None, Obj(execution_protection=D(90)))},
               round_legs={KEY: [Obj(trading_day=day, price=D(100), side=side)]})
    leg = object.__new__(dynamic.Leg)
    leg.contract = KEY
    leg.manager = Obj(policy=Obj(staged=True, book=book), minutes={(KEY, START): Obj(execution=Obj(facts=None))})
    leg.packet = Obj(minutes={START: Obj(open=D(100), session=Obj(day=day))}, days={day: None})
    leg.config = Obj(slippage_ticks=2)
    leg.tick = D('0.5')
    order, child = Obj(is_final=lambda: False), dict(position_effect='OPEN', side='BUY' if sign == 1 else 'SELL')
    leg.orders = {42: (order, child, dict(add_to='opener'))}
    leg.env = Obj(broker=Obj(cancel_order=cancelled.append))
    leg.guard(START)
    assert cancelled == [order] and child['candidate_guard'] == 'ADD_NOT_PROFITABLE'
