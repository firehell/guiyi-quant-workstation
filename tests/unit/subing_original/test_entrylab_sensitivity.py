"""Do not confuse period attribution within a mixed account with a restricted account."""
from types import SimpleNamespace

import pytest

from scripts.research import subing_entrylab_sensitivity as lab, subing_entrylab_sensitivity_report as viewer


def event(period, side):
    return dict(at='2024-12-23T10:00:00+08:00', side=side, frequency=period, reason='PASS', action='OPEN',
                contract='JM2505', scale='test', cross_at='2024-12-23T10:00:00+08:00', structure={}, kind='CROSS',
                source='bar', quick=False, light=False)


def test_filter_precedes_conflicting_side_arbitration():
    events = [event('15m', 'LONG'), event('30m', 'LONG'), event('60m', 'SHORT')]
    assert not lab.study.signals.schedule(events, 'wait')
    for arm in ('hour', 'trail'):
        narrowed = viewer.decisions(events, arm)
        selected, = lab.study.signals.schedule(narrowed, 'wait').values()
        assert selected['side'] == 'SHORT' and selected['frequency'] == '60m'
        assert [e['reason'] for e in narrowed] == ['HOUR_ONLY', 'HOUR_ONLY', 'PASS']
    assert viewer.decisions(events, 'wide') == events
    assert all(e['action'] == 'OPEN' for e in events)
    with pytest.raises(ValueError, match='SENSITIVITY_ARM'):
        viewer.decisions(events, 'other')


def test_closed_development_scope(monkeypatch):
    raw = [event('15m', 'LONG'), event('60m', 'SHORT')]
    monkeypatch.setattr(lab.first, 'derive', lambda *_: dict(impulse=raw, force=raw[1:]))
    result = lab.derive(None, None, None, {'known': True})
    assert result['wide'] == raw and result['hour'] == result['trail'] == raw[1:]
    with pytest.raises(ValueError, match='DEVELOPMENT_ONLY'):
        lab.derive(None, None, None, None)
    for w in ('history', 'transfer'):
        with pytest.raises(ValueError, match='SENSITIVITY_SCOPE'):
            lab.freeze(dict(window=w, product='jm'), 'hour', [], [], {})


@pytest.mark.parametrize('arm', lab.ARMS)
def test_fixed_management(monkeypatch, arm):
    class Trail:
        def __init__(self, *args):
            pass
    manager = Trail() if arm == 'trail' else object()
    policy = SimpleNamespace(book=None, managed=[], managers={'k': manager})
    monkeypatch.setattr(lab.holding, 'Trail', Trail)
    monkeypatch.setattr(lab.holding, 'build', lambda *_: SimpleNamespace(policy=policy))
    run = lab.build(({'k': object()},), {'k': {}}, {'arm': arm}, None, None)
    assert isinstance(run.policy.managers['k'], Trail) is (arm in ('wide', 'trail'))
