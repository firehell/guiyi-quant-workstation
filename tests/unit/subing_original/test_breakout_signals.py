from copy import deepcopy
from decimal import Decimal as D

import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_breakout_replay as run
from tests.unit.subing_original.test_quality_holding import held, daily, sixth, extension

s = run.signals


def candidate(volume='200', path='TREND', **facts):
    key = dict(contract='J2609', at='2026-05-07T10:00:00+08:00', side='LONG',
               trading_day='2026-05-07', source='first')
    e = dict(key, volume=volume, previous='100', action='OPEN', reason='PASS', aligned=True, quick=False,
             frequency='60m', facts=dict(local='ALIGNED'), evidence=dict(breakout=True, stretched=False),
             impulse=D(volume) >= 300, light=path != 'TREND', path=path, kind='CROSS', near='NEAR',
             structure=dict(stage='EARLY'))
    return e, dict(key, facts=dict(dict.fromkeys(s.FIELDS, True), **facts))


@pytest.mark.parametrize('path', ['TREND', 'TACTICAL'])
@pytest.mark.parametrize('volume', ['200', '299', '300', '500', '601'])
def test_inclusive_triple_no_artificial_ceiling_or_parent_mutation(path, volume):
    e, p = candidate(volume, path, inner=False)
    prior = deepcopy(e)
    for arm in s.ARMS:
        veto = D(volume) < 300 and (arm in ('triple', 'inside', 'joint') or arm == 'short3' and path == 'TACTICAL')
        assert (s.revise(e, p['facts'], arm)['action'] == 'SKIP') == veto
        assert e == prior


@pytest.mark.parametrize('arm,key,reason', [
    ('inside', 'inner', 'INNER_UNKNOWN'), ('sync', 'lower', 'LOWER_UNKNOWN'),
    ('clock', 'clock', 'CLOCK_UNKNOWN'), ('interest', 'interest', 'INTEREST_UNKNOWN')])
def test_unknown_veto_is_specific(arm, key, reason):
    e, p = candidate(path='TACTICAL', **{key: None})
    assert s.classify(e, p['facts'], arm) == reason
    e, p = candidate('300', 'FAR', **{key: None})
    assert s.classify(e, p['facts'], 'joint') == 'FAR'


@pytest.mark.parametrize('swing,turn,day,passed', [
    (False, True, True, False), (True, False, False, False), (True, True, False, True), (True, False, True, True)])
def test_launch_and_trial_preserve_direction_and_clock(swing, turn, day, passed):
    e, p = candidate(swing=swing, turn=turn, day=day, lower=False)
    assert s.classify(e, p['facts'], 'start') == ('TREND' if passed else 'NO_TREND_START')
    assert s.revise(e, p['facts'], 'route') == (e if passed else dict(e, light=True, path='TACTICAL'))
    assert s.classify(e, p['facts'], 'joint') == ('TREND' if passed else 'LOWER_CONFLICT')


@pytest.mark.parametrize('changes', [
    dict(volume='199'), dict(near='FAR'), dict(at='2026-05-07T14:50:00+08:00'), dict(kind='FOLLOW'),
    dict(structure=dict(stage='LATE', trend='LONG')), dict(evidence=dict(breakout=True, stretched=True))])
def test_no_fallback_when_trial_not_eligible(changes):
    e, p = candidate(swing=False)
    assert s.classify(dict(e, **changes), p['facts'], 'route') == 'NO_TREND_START'


def test_signed_prefix_and_proof_join():
    e, proof = candidate(swing=False)
    skip = dict(e, action='SKIP', reason='ALREADY_USED', source='other')
    rows = [e, skip]
    cut = dict(contract=e['contract'], through=e['trading_day'], events=2, sha256=digest(rows))
    events, cuts = s.transform(rows, [proof], [cut], 'route')
    assert events == [dict(e, path='TACTICAL', light=True), skip]
    assert cuts == [dict(cut, sha256=digest(events))]
    for broken in ([], [proof, proof], [dict(proof, source='other')], [dict(proof, side='SHORT')]):
        with pytest.raises(ValueError, match='BREAKOUT_'):
            s.transform(rows, broken, [cut], 'route')
    with pytest.raises(ValueError, match='BREAKOUT_CUT'):
        s.transform(rows, [proof], cuts, 'route')
    for broken in (dict(e, aligned=False), dict(e, frequency='15m'), dict(e, impulse=True)):
        with pytest.raises(ValueError, match='BREAKOUT_'):
            s.change([broken], [proof], 'route')


def build(inputs, points, snap, events, chosen):
    return run.build(inputs, points, dict(snap, holding=run.control.VERSION), events, chosen)


@pytest.mark.parametrize('arm', s.ARMS)
@pytest.mark.parametrize('side,edge,price', [('LONG', 'low', '102'), ('SHORT', 'high', '98')])
def test_first_adverse_far_protection_unchanged(monkeypatch, arm, side, edge, price):
    p = held(monkeypatch, arm, 'FAR', side, qty=1, builder=build)
    p.m.physical.data['60m'][0][edge] = price
    p.step(60, close=str(100+p.sign))
    assert p.m.pending.reasons == (extension.WARN,) and p.m.pending.action == 'CLEAR'


@pytest.mark.parametrize('path', ['FAR', 'TREND', 'TACTICAL'])
def test_only_far_can_pass_to_daily(monkeypatch, path):
    p = held(monkeypatch, 'route', path, qty=1, builder=build)
    daily(p)
    assert bool(sixth(p)['handover']) == (path == 'FAR')
