import pytest

from app.backtest_center.codec import digest
from scripts.research import subing_breakout_report as report
from tests.unit.subing_original.test_breakout_signals import candidate, daily, held, sixth, extension

study = report.surge


@pytest.mark.parametrize('arm', study.ARMS)
@pytest.mark.parametrize('path', ['TREND', 'TACTICAL', 'FAR'])
@pytest.mark.parametrize('oi', [True, False, None])
def test_only_defined_surge_is_affected(arm, path, oi):
    e, p = candidate('300', path, interest=oi)
    cut = dict(contract=e['contract'], through=e['trading_day'], events=1, sha256=digest([e]))
    data, cuts = study.transform([e], [p], [cut], arm)
    report.verify_surge([e], data, [p], arm)
    assert cuts == [dict(cut, sha256=digest(data))]
    if arm == 'unbacked' and oi is False:
        assert data[0]['reason'] == 'SURGE_NOT_BACKED'
    elif arm == 'skip_surge' and path == 'TREND':
        assert data[0]['reason'] == 'TREND_SURGE'
    elif arm == 'brief_surge' and path == 'TREND':
        assert data == [dict(e, path='TACTICAL', light=True)]
    else:
        assert data == [e]


@pytest.mark.parametrize('arm', study.ARMS)
def test_no_signal_revival_or_impact_below_three(arm):
    e, p = candidate('299', interest=False)
    skip = dict(e, action='SKIP', reason='NO_LOCAL_BREAK', source='prior')
    assert study.change([skip, e], [p], arm) == [skip, e]
    with pytest.raises(ValueError, match='SURGE_OUTSIDE_SCOPE'):
        report.verify_surge([e], [skip], [p], arm)


def test_unknown_only_when_proof_missing_and_surge_opened():
    e, p = candidate('300', interest=None)
    r = dict(contract=e['contract'], signal_at=e['at'], side=e['side'], closed=False)
    for flag in (None, False, True):
        item = dict(p, facts=dict(p['facts'], interest=flag))
        result = report.missing_oi([e], [item], dict(rounds=[r]))
        assert result == dict(missing_oi=int(flag is None), missing_oi_opened=int(flag is None), missing_oi_closed=0)


@pytest.mark.parametrize('change', [dict(kind='FOLLOW'), dict(near='FAR'), dict(at='2026-05-07T15:00:00+08:00')])
def test_no_unsafe_trial(change):
    e, p = candidate('301')
    e.update(change)
    p.update(at=e['at'])
    revised, = study.change([e], [p], 'brief_surge')
    assert revised['action'] == 'SKIP' and revised['reason'] == 'TREND_SURGE'


def builder(inputs, points, snap, events, chosen):
    return study.build(inputs, points, dict(snap, holding=study.control.VERSION), events, chosen)


@pytest.mark.parametrize('arm', study.ARMS)
@pytest.mark.parametrize('path', ['FAR', 'TACTICAL', 'TREND'])
def test_transfer_kept(monkeypatch, arm, path):
    p = held(monkeypatch, arm, path, qty=1, builder=builder)
    daily(p)
    assert bool(sixth(p)['handover']) == (path == 'FAR')


@pytest.mark.parametrize('arm', study.ARMS)
@pytest.mark.parametrize('side,edge,price', [('LONG', 'low', '102'), ('SHORT', 'high', '98')])
def test_far_remains_protected(monkeypatch, arm, side, edge, price):
    p = held(monkeypatch, arm, 'FAR', side, qty=1, builder=builder)
    p.m.physical.data['60m'][0][edge] = price
    p.step(60, close=str(100+p.sign))
    assert p.m.pending.reasons == (extension.WARN,) and p.m.pending.action == 'CLEAR'
