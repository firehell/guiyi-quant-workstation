from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from scripts.research import subing_relearn_joint as study


def example(side='LONG'):
    evidence = dict(available=True, same_side=True, minutes=15, deviation='0.002',
                    opening=dict(available=True, deviation='0.003', vwap_aligned=True))
    structure = dict(ready=True, false_break=False, in_box=False, break_status='NONE')
    event = dict(reason='PASS', kind='CROSS', side=side, aligned=True, rank_near='FAR', near='NEAR',
                 opening='P17_RANGE_EXIT_CONFIRMED', structure=structure, impulse=False,
                 facts=dict(upper={'30m': dict(trend=True), '60m': dict(trend=True), '1d': dict(trend=True)}))
    votes = dict(macd=True, volume=True, vwap=None, midpoint=True, breakout=False)
    return event, evidence, votes


def test_joint_requires_three_observed_supports_and_all_earlier_horizons():
    event, line, votes = example()
    assert study.admission(event, line, votes, 'joint') == ('PASS', False)
    votes['volume'] = False
    assert study.admission(event, line, votes, 'joint')[0] == 'FEWER_THAN_THREE'
    assert study.admission(event, line, votes, 'line') == ('PASS', False)
    event['facts']['upper']['60m']['trend'] = False
    assert study.admission(event, line, votes, 'joint')[0] == 'TIMEFRAME_DISAGREEMENT'


@pytest.mark.parametrize('arm', study.ARMS)
@pytest.mark.parametrize('side,move', [('LONG', '0.010'), ('SHORT', '-0.010')])
def test_no_uncertain_contrary_or_unstable_opening(arm, side, move):
    event, line, votes = example(side)
    line['opening'].update(deviation=move, vwap_aligned=False)
    assert study.admission(event, line, votes, arm)[0] == 'WAIT_STABLE'
    line.update(minutes=20, deviation=move)
    assert study.admission(event, line, votes, arm)[0] == 'WAIT_STABLE'
    line.update(deviation='0.002' if side == 'LONG' else '-0.002')
    assert study.admission(event, line, votes, arm) == ('PASS', True)
    line['same_side'] = False
    assert study.admission(event, line, votes, arm)[0] == 'VWAP_DIRECTION'
    line.update(available=False, same_side=None)
    assert study.admission(event, line, votes, arm)[0] == 'UNAVAILABLE_VWAP'


@pytest.mark.parametrize('block', ['LOCAL_EMA', 'DAY_UNKNOWN', 'DAY_WEAKENING', 'COUNTER_TAIL',
                                  'OPENING_BOX', 'UNPROVEN', 'FAILED_BREAK', 'UNKNOWN_STRUCTURE'])
def test_trial_never_overrides_protection(block):
    event, line, votes = example()
    event.update(reason=block, impulse=True)
    assert study.admission(event, line, votes, 'discretion') == (block, False)


@pytest.mark.parametrize('reason', ['SPACE', 'RANGE', 'UPPER_EMA', 'LATE_TREND'])
def test_discretion_is_one_lot_only_and_needs_volume(reason):
    event, line, votes = example()
    event['reason'] = reason
    assert study.admission(event, line, votes, 'discretion') == ('PASS', True)
    assert study.admission(event, line, votes, 'line') == (reason, False)
    votes.update(volume=False, vwap=True, breakout=True)
    assert study.admission(event, line, votes, 'discretion') == (reason, False)
    votes['volume'] = True
    event.update(near='FAR')
    assert study.admission(event, line, votes, 'discretion') == (reason, False)
    event['impulse'] = True
    assert study.admission(event, line, votes, 'discretion') == ('PASS', True)
    event['kind'] = 'BREAK'
    assert study.admission(event, line, votes, 'discretion') == (reason, False)


def test_cross_uses_strictly_prior_complete_window_not_prior_midpoint_at_today_price():
    event, _, _ = example()
    start = datetime(2025, 3, 5, 1, tzinfo=timezone.utc)
    ends = [start + timedelta(minutes=15 * i) for i in range(23)]
    rows = [dict(epoch='one', close='20', source=str(i), factor_ready=True, completed=True, quality='VERIFIED',
                 bar_end=t.isoformat(), confirmed_at=t.isoformat()) for i, t in enumerate(ends)]
    part = SimpleNamespace(data={'15m': rows}, ends={'15m': ends})
    event.update(frequency='15m', at=ends[21].isoformat())
    event['facts']['supports'] = dict(midpoint=True)
    rows[21]['close'] = '25'
    assert study.crossed(part, event)
    rows[22]['epoch'] = 'future'
    assert study.crossed(part, event)
    rows[20]['close'] = '21'
    assert not study.crossed(part, event)
    rows[20]['epoch'] = 'prior'
    assert study.crossed(part, event) is None


def test_earlier_trial_does_not_reopen_a_later_confirmation(monkeypatch):
    first, line, _ = example()
    first.update(reason='UPPER_EMA', action='OBSERVE', frequency='15m', contract='X', cross_at='a')
    first['facts']['supports'] = dict(macd=True, volume=True, midpoint=True, breakout=False)
    other = dict(first, kind='BREAK', action='OPEN', reason='PASS')
    line['opening']['bounds'] = dict(extended=False, slope=True)
    line.update(bounds=dict(same_side=True, stable=True), previous=None)
    monkeypatch.setattr(study.vwap, 'observe', lambda *a: [dict(line, cross=False)] * 2)
    monkeypatch.setattr(study.fast, 'observe', lambda *a: [dict(available=True, aligned=False)] * 2)
    monkeypatch.setattr(study, 'crossed', lambda *a: True)
    result = study.assess(({'X': None},), [first, other])
    assert [(r['action'], r['light']) for r in result['discretion']] == [('OPEN', True)]
    assert [r['action'] for r in result['joint']] == ['OBSERVE', 'OPEN']
    assert [r['action'] for r in result['line']] == ['OBSERVE', 'OPEN']
    assert [r['reason'] for r in result['fast']] == ['UPPER_EMA', 'FAST_AGAINST']


@pytest.mark.parametrize('sign', [1, -1])
def test_bound_neither_replaces_vwap_nor_votes_inside_interval(sign):
    from decimal import Decimal as D
    bounds = study.vwap.envelope
    middle = bounds(D(100), sign, D(199), D(201), D(2))
    assert middle['same_side'] is None and middle['stable'] and not middle['extended']
    edge = bounds(D(100 + sign), sign, D(200), D(200), D(2))
    assert edge['same_side'] and edge['extended'] and not edge['stable']
    against = bounds(D(100 - sign), sign, D(200), D(200), D(2))
    assert against['same_side'] is False
    assert bounds(D(100), sign, D(0), D(0), D(0))['same_side'] is None
    line = dict(bounds=edge, previous=dict(bounds=middle), minutes=15,
                opening=dict(bounds=dict(extended=True, slope=None)))
    proof = study.conservative(line)
    assert proof['side'] and proof['cross'] is None and not proof['opening_known']
    event, _, votes = example('LONG' if sign == 1 else 'SHORT')
    assert study.bounded_admission(event, proof, votes, 'bounds')[0] == 'OPENING_UNKNOWN'
    line['previous'] = dict(bounds=against)
    line['opening']['bounds']['slope'] = False
    proof = study.conservative(line)
    assert proof['cross'] and proof['chase']
    assert study.bounded_admission(event, proof, votes, 'bounds')[0] == 'WAIT_STABLE'
    assert study.bounded_admission(event, dict(proof, minutes=20, stable=True), votes, 'bounds') == ('PASS', True)
