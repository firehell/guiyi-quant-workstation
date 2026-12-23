"""Controlled 60-minute callbacks with genuine holding book and explicit test receipts."""
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace as NS

import pytest

from guiyi_quant.subing_original.account import Lot
from scripts.research import subing_quality_extension as extension
from scripts.research import subing_quality_holding as policy, subing_quality_timing as timing
from tests.unit.subing_original.test_account import minute
from tests.unit.subing_original.test_carry_holding import signal
from tests.unit.subing_original.test_course_holding import DAY, KEY, START, MINUTE, p9
from tests.unit.subing_original.test_dynamic_confirmed import reduce
from tests.unit.subing_original.test_relearn_holding import setup
from tests.unit.subing_original.test_relearn_execution import stamp


def held(monkeypatch, arm='harvest', path='TREND', side='LONG', qty=4, builder=policy.build, **options):
    p = setup(side, '60m', opened=False, light=qty == 1, **options)
    event = signal(path, side, '60m', qty == 1)
    run = NS(policy=p, legs=[NS(contract=KEY, guard=lambda at: None)])
    monkeypatch.setattr(policy.carry.parent.lab, 'build', lambda *args: run)
    assert builder((p.physical,), {KEY: p.m.points}, dict(arm=arm), [event], {START: event}) is run
    p.m = p.managers[KEY]
    p.m.entry_context = p.context
    p.m.queue(p.intent)
    p.book.round_legs[KEY][0] = replace(p.book.round_legs[KEY][0], quantity=qty)
    p.book.positions[KEY].lots[0] = replace(p.book.positions[KEY].lots[0], quantity=qty)
    p.m.receive(p.book.round_legs[KEY][0])
    return p


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
@pytest.mark.parametrize('qty', [2, 4])
def test_take_one_only_on_first_eligible_close_and_wait_for_receipt(monkeypatch, side, qty):
    p = held(monkeypatch, side=side, qty=qty)
    p.step(60)
    assert not p.m.pending
    p.step(120, close=str(100 + p.sign * 5))
    assert p.m.pending.action == 'REDUCE' and p.m.pending.quantity == 1
    assert p.m.pending.reasons == (policy.HARVEST,) and p.m.pending.confirmed_at > stamp(120)
    assert p.m.state.quantity == qty
    reduce(p, 121)
    p.step(180, close=str(100 + p.sign * 6))
    assert not p.m.pending and p.m.state.quantity == qty - 1


@pytest.mark.parametrize('options', [dict(qty=1), dict(target=None), dict(path='TACTICAL', qty=1),
                                     dict(path='FAR', qty=1), dict(arm='room'), dict(arm='range'),
                                     dict(arm='light'), dict(arm='quick'), dict(arm='handover')])
def test_retain_base_lot_and_do_not_leak_across_paths_or_arms(monkeypatch, options):
    p = held(monkeypatch, **options)
    p.step(60, close='109')
    assert not p.m.pending


def test_third_is_inclusive_never_fourth_or_repeated_while_pending(monkeypatch):
    p = held(monkeypatch)
    p.step(60)
    p.step(120)
    p.step(180, close='105')
    first = p.m.pending
    assert first.reasons == (policy.HARVEST,)
    p.step(240, close='106')
    assert p.m.pending == first
    p = held(monkeypatch)
    for n in (60, 120, 180):
        p.step(n)
    p.step(240, close='106')
    assert not p.m.pending


def test_accumulated_lots_and_add_loss_preserve_priority(monkeypatch):
    p = held(monkeypatch)
    first = p.book.round_legs[KEY][0]
    add = replace(first, decision_id='add', fill_id='second', price=D(104), fill_at=stamp(2), bar_end=stamp(2))
    p.book.positions[KEY].lots.append(Lot(add.quantity, add.price, DAY))
    p.book.round_legs[KEY].append(add)
    p.m.queued_add = 'add'
    p.m.receive(add)
    p.step(60, close='106')
    assert not p.m.pending
    p.step(120, close='107')
    assert p.m.pending.reasons == (policy.HARVEST,)
    p = held(monkeypatch, target='1')
    p.book.positions[KEY].lots.append(Lot(add.quantity, add.price, DAY))
    p.book.round_legs[KEY].append(add)
    p.m.queued_add = 'add'
    p.m.receive(add)
    p.step(60, close='103')
    assert not p.m.pending and p.m._losing_add(stamp(60), D(103))


@pytest.mark.parametrize('fields,reason', [
    (dict(close='105', dif='-1'), 'A20_REVERSE_CROSS'),
    (dict(close='105', ema='106'), 'B19_STRICT_MANAGING_CLOSE_THROUGH_EMA21'),
    (dict(close='85', low='82'), p9.REASON)])
def test_prior_protections_win(monkeypatch, fields, reason):
    p = held(monkeypatch)
    p.step(60, **fields)
    assert p.m.pending.reasons == (reason,)


def test_existing_extreme_reduction_is_not_labeled_as_a_harvest(monkeypatch):
    p = held(monkeypatch)
    p.m.physical.data['60m'][0].update(low='106', close='107')
    p.step(60, close='105')
    assert p.m.pending.reasons == ('FIRST_PREVIOUS_EXTREME',)
    p.step(120, close='106')
    assert p.m.pending.reasons == ('FIRST_PREVIOUS_EXTREME',)


def daily(p):
    part = p.m.physical
    ends = [stamp(300) - timedelta(days=n) for n in (2, 1, 0)]
    part.ends['1d'] = ends
    part.data['1d'] = [dict(part.data['60m'][i], bar_end=end.isoformat(), trading_day=end.date().isoformat(),
                            confirmed_at=(end + p9.TICK).isoformat(), source='daily' + str(i))
                       for i, end in enumerate(ends)]
    return part.data['1d']


def sixth(p, **fields):
    # The first five completed 60m bars end day one. The sixth belongs to day two.
    p.session = replace(p.session, end=stamp(300))
    p.book._windows[KEY, DAY] = (p.session,)
    for n in (60, 120, 180, 240, 300):
        p.step(n)
        assert not p.managed[-1]['handover']
    day = timedelta(days=1)
    session = replace(p.session, start=START + day, end=stamp(300) + day, trading_day=DAY + day)
    p.book._windows[KEY, DAY + day] = (session,)
    end = stamp(60) + day
    part = p.m.physical
    part.ends['60m'][-1] = end
    row = part.data['60m'][-1]
    row.update(bar_end=end.isoformat(), confirmed_at=(end + p9.TICK).isoformat(),
               trading_day=session.trading_day.isoformat(), **fields)
    point = p.m.points['60m'].pop(stamp(360))
    point['confirmed_at'] = row['confirmed_at']
    p.m.points['60m'][end] = point
    mark = minute(1, day=1, product='rb', contract=KEY, close=row['close'])
    bar = replace(mark.execution.bar, bar_end=end, confirmed_at=end, session_close_at=session.end)
    mark = replace(mark, execution=replace(mark.execution, bar=bar), received_at=end, facts_known_at=end-MINUTE)
    p.book.observe(mark, D(1000000), D(1000000))
    p.sync_exit(KEY)
    p.manage(mark)
    return p.managed[-1]


@pytest.mark.parametrize('side', ['LONG', 'SHORT'])
def test_handover_requires_all_three_daily_closes_and_six_safe_local_closes(monkeypatch, side):
    p = held(monkeypatch, arm='handover', side=side)
    days = daily(p)
    result = sixth(p)
    assert result['quality_days'] == [{k: d[k] for k in ('bar_end', 'confirmed_at', 'source')} for d in days]
    assert result['handover']['upper_end'] == days[-1]['bar_end']
    assert p.m.state.period == p.book.management_period(KEY)
    assert p.m.state.period.active_frequency == '1d' and p.m.state.period.active_since > policy.AT(result['at'])


@pytest.mark.parametrize('i,change', [(0, dict(ema='104')), (1, dict(dif='0')), (0, dict(epoch=2)),
                                     (0, dict(factor_ready=False)), (1, dict(completed=False)),
                                     (1, dict(quality='UNKNOWN')), (2, dict(phase='WARMUP')),
                                     (2, dict(ema='96')), (2, dict(confirmed_at=(stamp(60)+timedelta(days=1)).isoformat()))])
def test_daily_veto_does_not_fall_back_to_an_earlier_or_later_day(monkeypatch, i, change):
    p = held(monkeypatch, arm='handover')
    days = daily(p)
    days[i].update(change)
    row = sixth(p)
    assert not row['handover'] and 'quality_days' not in row


@pytest.mark.parametrize('arm,path,expected', [('room', 'TREND', False), ('range', 'TREND', False),
                                              ('handover', 'TACTICAL', False), ('handover', 'FAR', True),
                                              ('harvest', 'FAR', True), ('quick', 'FAR', True)])
def test_only_trend_management_is_changed(monkeypatch, arm, path, expected):
    p = held(monkeypatch, arm=arm, path=path, qty=1)
    daily(p)[0]['dif'] = '-2'
    row = sixth(p)
    assert bool(row['handover']) == expected and 'quality_days' not in row


@pytest.mark.parametrize('options,fields', [(dict(counter=True), {}), ({}, dict(close='100')), ({}, dict(dif='-1'))])
def test_no_approval_against_day_without_profit_or_with_reverse_action(monkeypatch, options, fields):
    p = held(monkeypatch, arm='handover', **options)
    daily(p)
    row = sixth(p, **fields)
    assert not row['handover'] and 'quality_days' not in row


@pytest.mark.parametrize('side,edge,price', [('LONG', 'low', '102'), ('SHORT', 'high', '98')])
@pytest.mark.parametrize('arm,path', [('far_warn', 'FAR'), ('far_warn', 'TACTICAL'),
                                      ('far_warn', 'TREND'), ('far_local', 'FAR')])
def test_first_adverse_close_one_lot(monkeypatch, side, edge, price, arm, path):
    p = held(monkeypatch, arm, path, side, qty=1, builder=extension.build)
    p.m.physical.data['60m'][0][edge] = price
    p.step(60, close=str(100+p.sign))
    if (arm, path) == ('far_warn', 'FAR'):
        assert p.m.pending.action == 'CLEAR' and p.m.pending.quantity == 1
        assert p.m.pending.reasons == (extension.WARN,) and p.m.state.quantity == 1
        assert not p.book.expects_management_close(KEY)
        assert p.managed[-1]['status'] == 'CLEAR'
    else:
        assert not p.m.pending


def test_warning_strict_and_prior_exit_precedes_it(monkeypatch):
    p = held(monkeypatch, 'far_warn', 'FAR', qty=1, builder=extension.build)
    p.m.physical.data['60m'][0]['low'] = '102'
    p.step(60, close='102', low='101')
    assert not p.m.pending
    p.step(120, close='99', ema='102')
    assert p.m.pending.reasons == ('B19_STRICT_MANAGING_CLOSE_THROUGH_EMA21',)


@pytest.mark.parametrize('arm,path,expected', [('far_local', 'FAR', False), ('far_warn', 'FAR', True),
                                               ('far_local', 'TREND', False), ('far_warn', 'TREND', False)])
def test_supplement_does_not_relax_trend_handover(monkeypatch, arm, path, expected):
    p = held(monkeypatch, arm, path, qty=1, builder=extension.build)
    daily(p)
    assert bool(sixth(p)['handover']) is expected


@pytest.mark.parametrize('side,edge,price', [('LONG', 'low', '102'), ('SHORT', 'high', '98')])
def test_before_transfer_uses_first_adverse_60m_close(monkeypatch, side, edge, price):
    p = held(monkeypatch, 'far_before', 'FAR', side, qty=1, builder=timing.build)
    p.m.physical.data['60m'][0][edge] = price
    p.step(60, close=str(100+p.sign))
    assert p.m.pending.reasons == (extension.WARN,) and p.m.pending.action == 'CLEAR'


def test_after_transfer_delegates_to_the_original_daily_rule(monkeypatch):
    p = held(monkeypatch, 'far_before', 'FAR', qty=1, builder=timing.build)
    daily(p)
    assert sixth(p)['handover']['active_frequency'] == '1d'
    monkeypatch.setattr(extension.Manager, '_protection', lambda *args: pytest.fail('new daily stop'))
    monkeypatch.setattr(policy.Manager, '_protection', lambda *args: ('original', None))
    assert p.m._protection(NS(frequency='1d'), D(0), None) == ('original', None)
    with pytest.raises(ValueError, match='TIMING_PERIOD'):
        p.m._protection(NS(frequency='60m'), D(0), None)
