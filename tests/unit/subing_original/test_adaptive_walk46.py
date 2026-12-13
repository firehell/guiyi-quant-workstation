from collections import Counter
from datetime import date, datetime, timedelta

from scripts.research import subing_adaptive_walk46 as walk


def test_windows_exclude_full_reserved_fold_and_preserve_prior_twelve_months():
    folds = list(walk.periods())
    assert folds[0] == (1,date(2023,1,1),date(2024,1,1),date(2024,3,31))
    assert folds[8][-1] == walk.END == date(2026,3,31)
    assert folds[-1] == (10,date(2025,4,1),date(2026,4,1),date(2026,6,30))
    assert all(x[3]+timedelta(days=1) == y[2] for x,y in zip(folds, folds[1:]))


def test_endpoints_within_eight_cannot_reenter_or_use_partial_labels():
    day = date(2025,2,18)
    rows = [dict(close=100-i,trading_day=str(day),bar_end=i) for i in range(20)]
    signals = [dict(index=i,side='SHORT') for i in (0,8,9,13)]
    results = walk.outcomes(signals,rows,day)
    assert [r['state'] for r in results] == ['KEPT','OVERLAP','KEPT','CENSORED']
    assert results[0]['moves'] == {'3':'WITH','5':'WITH','8':'WITH'}
    assert all('moves' not in r for r in results if r['state'] != 'KEPT')


def test_historical_geometry_is_separate_from_accounts():
    report = walk.report()
    assert report['account_folds'] == 0 and report['independent_score'] is None
    assert len(report['folds']) == 10 and report['folds'][-1]['status'] == 'RESERVED_BLIND_INTERSECTION'
    assert 'events' not in report['folds'][-1]
    summary = report['counts']
    assert (summary['raw'],summary['kept'],summary['censored'],summary['overlap']) == (913,632,6,275)
    assert summary['base']['NEAR']['moves']['8']['WITH'] == 90
    assert summary['relative04']['NEAR']['moves']['8']['WITH'] == 151
    for fold in report['folds'][:-1]:
        assert fold['prefix_checks'] and fold['status'] == 'DESCRIPTIVE'
        keys = Counter()
        for r in fold['events']:
            assert fold['first'] <= r['day'] <= fold['through']
            assert datetime.fromisoformat(fold['first_session']) < datetime.fromisoformat(r['at'])
            if r['relative04'] != 'UNPROVEN':
                assert r['same_group'] >= 60 and set(r['votes']) == {r['relative04']}
            if r['state'] == 'KEPT':
                assert keys[r['contract']] <= r['index']
                keys[r['contract']] = r['index'] + 9


def test_rank1_only_background_keeps_every_signal_even_if_no_group_is_warm():
    result = walk.report(rank1_only=True)
    assert result['exploratory_sensitivity'] == 'RANK1_ONLY_CROSS_BACKGROUND'
    assert result['counts']['base']['NEAR']['n'] == 137
    assert result['counts']['relative04']['UNPROVEN']['n'] == result['counts']['kept'] == 632
