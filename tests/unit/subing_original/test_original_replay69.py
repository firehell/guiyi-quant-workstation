from dataclasses import replace
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_replay69 as r


def test_passive_action_preserves_separate_evidence_labels():
    for status in ('HOLD', 'WAIT_EVIDENCE'):
        assert r.outcome(status, None, 0, None) == 'NO_ORDER'
        with pytest.raises(ValueError, match='PASSIVE'):
            r.outcome(status, 'CLEAR', 4, None)
    assert r.outcome('HANDOVER', None, 0, '60m') == 'TO_60m'
    assert r.outcome('EXIT_INTENT', 'REDUCE', 1, None) == 'REDUCE_1'
    with pytest.raises(ValueError, match='ACTION'):
        r.outcome('EXIT_INTENT', 'CLEAR', 0, None)


def test_prefix_hides_later_management_facts_in_every_stream():
    source = SimpleNamespace(product='jm', contract=r.KEY, ends={'15m': [1, 2, 3], '30m': [2, 4], '1d': [4]},
                             data={'15m': ['a','b','c'], '30m': ['d','e'], '1d': ['f']})
    view = r.Prefix(source, 2)
    assert view.ends == {'15m': [1, 2], '30m': [2], '1d': []}
    assert view.data == {'15m': ['a','b'], '30m': ['d'], '1d': []}
    assert len(source.ends['15m']) == 3


def test_only_exact_obligation_can_consume_the_old_receipt():
    if not (r.old.ROOT / 'output/subing-original-clock-08/verified-v2/training-base.json').exists():
        pytest.skip('Local training archive unavailable')
    report = r.old.archive('training')['report']
    raw = report['fills'][1]
    leg = r.receipt(raw)
    ref = next(x['exit'] for x in report['holding_trace'] if x['exit'])
    order = dict(ref, confirmed_at=r.AT(ref['confirmed_at']), intent_id='current')
    local = r.align(leg, ref, SimpleNamespace(**order))
    assert local == replace(leg, decision_id='current')
    assert leg.decision_id == ref['intent_id'] != 'current'
    for change in (dict(confirmed_at=leg.fill_at), dict(remaining=2), dict(position_id='other'),
                   dict(contract='JM2609'), dict(action='CLEAR')):
        with pytest.raises(ValueError, match='EXIT_RECEIPT'):
            r.align(leg, ref, SimpleNamespace(**{**order, **change}))
    for change in (dict(trading_day='2026-04-01'), dict(side='SHORT'), dict(contract='JM2609')):
        with pytest.raises(ValueError, match='RECEIPT'):
            r.receipt(dict(raw, **change))


def test_archived_replay_stops_on_first_disagreement_without_opening_credit():
    path = r.OUTPUT / 'eb76d97259910e7788e39864faaad37d95fe1ff7fbe8469fcb7a6c303f765cd7.json'
    if not path.exists():
        pytest.skip('Local management comparison unavailable')
    data = r.support.read(path.parent, path.stem)
    assert data['given_only'] and data['original_profit'] is data['independent_score'] is None
    assert data['decisions'] == {'DO_NOT_OPEN': 726, 'WAIT_EVIDENCE': 653}
    paths = data['results']['training'] + data['results']['development']
    assert len(paths) == 10 and sum(p['full'] for p in paths) == 8
    assert sum(p['cuts'] for p in paths) == 74
    assert sum(p['untested'] for p in paths) == 12
    for path in paths:
        assert all(x['same'] for x in path['events'][:-1])
        assert path['full'] == (path['remaining'] == 0)
    first, second = [p['events'][-1] for p in paths if not p['full']]
    assert first['current']['action'] == 'CLEAR_4' and first['old'] is None
    assert r.D(first['current']['floating']) == -3120
    assert second['current'] is None and second['old_frequency'] == '60m'
    assert second['period_since'].startswith('2026-03-06T14:30:')
