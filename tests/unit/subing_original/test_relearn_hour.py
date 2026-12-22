"""The extra study changes entries before simultaneous arbitration, without changing daily context."""
from copy import deepcopy
import pytest

from scripts.research import subing_relearn_hour as hour
from scripts.research import subing_relearn_report as report, subing_relearn_view as view
from scripts.research import subing_dynamic_signals as dynamic


def candidate(period, side):
    stamp = '2026-12-01T02:00:00+00:00'
    return dict(contract='JM2609', at=stamp, frequency=period, side=side, reason='PASS', action='OPEN',
                light=True, structure={}, source='p', scale='s', cross_at=stamp, kind='CROSS',
                aligned=True, facts=dict(upper={'1d': dict(against=False)}, ema='100'),
                quick=False, band=dict(mean_tr='2'))


def test_arbitration_after_restriction_preserves_parent_and_future_independence():
    both = [candidate('30m', 'SHORT'), candidate('60m', 'LONG')]
    original = deepcopy(both)
    assert not dynamic.schedule(both, 'wait')
    restricted = hour.restrict(both)
    assert restricted[:1] == hour.restrict(both[:1]) and both == original
    assert restricted[0]['reason'] == 'HOUR_ONLY' and not restricted[0]['light']
    assert restricted[1] == original[1]
    chosen, = dynamic.schedule(restricted, 'wait').values()
    assert chosen['frequency'] == '60m' and chosen['side'] == 'LONG'
    later = '2026-12-01T03:15:00+00:00'
    extra = dict(candidate('60m', 'SHORT'), at=later, cross_at=later)
    early = hour.study.rules.select(restricted)
    full = hour.study.rules.select(hour.restrict(both + [extra]))
    assert len(early) == 1 and len(full) == 2
    assert early == {t: e for t, e in full.items() if t < hour.study.AT(later)}


def test_guard_rejects_action_reason_drift_and_unsupported_period():
    for event in (dict(candidate('15m', 'SHORT'), action='OBSERVE'), candidate('5m', 'LONG')):
        with pytest.raises(ValueError, match='HOUR_INPUT'):
            hour.restrict([event])


def test_hour_has_distinct_decision_identity_and_cannot_select_15m():
    events = hour.restrict([candidate('15m', 'SHORT'), candidate('60m', 'LONG')])
    frozen = dict(arm='rules', entry=['60m'], study=hour.VERSION, study_protocol=hour.protocol(),
                  filters=hour.digest(events))
    frozen['input_sha256'] = hour.digest(frozen)
    at = hour.study.AT(events[0]['at'])
    result = hour.snapshot(frozen, events, {at: events[1]}, 'rules', 1)
    assert result['decision_policy'] == hour.VERSION + '_rules'
    with pytest.raises(ValueError, match='HOUR_INPUT'):
        hour.snapshot(frozen, events, {at: events[0]}, 'rules', 1)


def test_secondary_summary_retains_the_original_and_links_only_its_own_runs():
    primary = dict(tables=dict(forward={'1': {'rules': 2}}), comparison={'rules': 1},
                   review=[dict(case='D01', arm='rules')])
    merged = deepcopy(primary)
    merged.update(hour='protocol', prior=hour.digest(primary))
    merged['tables']['forward']['1']['hour_rules'] = 5
    merged['comparison']['hour_rules'] = 3
    merged['review'].append(dict(case='D01', arm='hour_rules'))
    assert report.without_hours(merged) == primary
    assert 'hour_rules' not in view.render(primary)
    html = view.render(merged)
    assert '@@' not in html and "arm.startsWith('hour_')?'hour/'" in html
