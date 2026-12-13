import pytest

from scripts.research import subing_original_combined32 as combined


def test_opening_recheck_is_not_a_signal():
    old = combined.range_only.RangeDecision('P18_UNPROVEN')
    new = combined.pressure.OpeningDecision('VWAP_STRENGTH_RECHECK')
    for base in ('WAIT_EVIDENCE', 'OBSERVE', 'DO_NOT_OPEN'):
        assert set(combined._pair(base, old, new).values()) == {base}
    assert combined._pair('OPEN_LONG', old, new) == dict(
        base='OPEN_LONG', opening31='WAIT_OPENING_RANGE', opening32='OPEN_LONG')


def test_paired_replay_keeps_every_cross_and_previous_swing_on_the_same_completed_tape():
    report = combined.joined_signals()
    assert report['study_only'] and report['intent'] is None and report['independent_score'] is None
    assert report['days'] == 43 and report['crosses'] == 71
    marks = report['closes']
    assert sum(marks['counts'].values()) == 981
    assert marks['transitions']['RECHECK->WAIT'] == 7
    assert marks['comparable'] == 111 and marks['different'] == 30
    assert [(r['price_only'], r['with_vwap']) for r in marks['p18']] == [(False, False), (True, True)]
    signals = report['signals']
    assert len({s['at'] for s in signals}) == len(signals) == 71
    for i, row in enumerate(signals):
        assert row['references'] == [s['at'] for s in signals[max(i-2, 0):i]]
        for panel in ('entry31', 'entry32'):
            assert row[panel]['opening31'] == row[panel]['opening32']
    assert sum(report['changes'].values()) == 17
    assert all(sum(actions.values()) == 71 for check in report['panels'].values() for actions in check.values())


def test_changed_volume_must_not_rewrite_geometry_or_make_an_intent():
    actual = dict(relative_geometry={'geometry': 'NEAR'}, result=dict(intent=None, counterfactual=False,
                                                                    action='OPEN_LONG'),
                  prior_market_only={'geometry': {'geometry': 'FAR'}})
    changed = dict(actual, result=dict(intent=None, counterfactual=True, action='DO_NOT_OPEN'))
    fact = dict(facts={'side': 'LONG'}, human_geometry='NEAR', evaluations={'actual': actual, '95': changed})
    with pytest.raises(ValueError, match='VOLUME_CHANGED_DECISION'):
        combined._distance_pairs({'example': fact})


def test_earlier_recovery_stops_at_each_chart_and_rejects_changed_tape(monkeypatch):
    from dataclasses import replace
    from datetime import datetime
    from decimal import Decimal

    from scripts.research import subing_original_prefix32 as recovery

    charts = recovery._charts()
    keys = {}
    for name, chart in charts.items():
        at = datetime.fromisoformat(chart['cutoff'])
        prior, last = chart['context'][-2:]
        local = combined.prior.facts._local('JM2605', at, dict(prior, ema=prior['ema21']),
                                            dict(last, ema=last['ema21']), chart['provenance']['m15_prefix_source_sha256'],
                                            chart['cross_height'])
        keys['JM2605', at] = [(name, combined.prior.facts.EntryFacts(local, 'LONG', 'EMA21'))]
    prefixes = recovery.earlier(keys)
    assert set(prefixes) == {'A12a', 'A12b', 'A12c', 'MAR02'}
    for name, proof in prefixes.items():
        assert len(proof.crosses) == 2
        assert proof.covered_through == datetime.fromisoformat(charts[name]['context'][-2]['bar_end'])
        assert proof.source_sha256 == charts[name]['provenance']['m15_prefix_source_sha256']
        assert all(x.market.bar_end <= proof.covered_through for x in proof.crosses)
    name, facts = next(iter(keys.values()))[0]
    wrong = replace(facts, market=replace(facts.market, height=Decimal('2')))
    with pytest.raises(ValueError, match='PREFIX32_CHART_CROSS'):
        recovery.earlier({('JM2605', facts.market.bar_end): [(name, wrong)]})
    monkeypatch.setattr(recovery, 'SHA', '0' * 64)
    with pytest.raises(FileNotFoundError):
        recovery.earlier(keys)
