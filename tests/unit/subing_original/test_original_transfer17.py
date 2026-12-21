from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction

import pytest

from guiyi_quant import subing_original_transfer17 as t
from scripts.research import subing_original_transfer17 as run


@pytest.fixture(scope='module')
def cases():
    return {k: v for k, v in run.old.prior.training_cases().items() if v.factors.cross.scope == t.b.SCOPE}


@pytest.mark.parametrize('data,target,expected', [
    ([], 5, 'NO_SUPPORT'),
    ([(4, True, 'a')], 4, 'L'),
    ([(4, True, 'a')], 5, 'NO_SUPPORT'),
    ([(6, False, 'a')], 4, 'NO_SUPPORT'),
    ([(6, False, 'a')], 6, 'R'),
    ([(4, True, 'a'), (6, False, 'b')], 5, 'GAP'),
    ([(4, True, 'a'), (4, False, 'b')], 9, 'CONFLICT'),
    ([(5, True, 'a'), (4, False, 'b')], 1, 'CONFLICT'),
])
def test_monotone_set(data, target, expected):
    assert t.identify(t.bounds(data), target, 'L', 'R') == expected


def test_negative_gap_and_two_scales(cases):
    f = cases['A13a'].factors
    gap = replace(f, cross=replace(f.cross, height_points=Decimal('-9')))
    result = run.project(gap, tuple(cases.values()), False)
    assert result['axes']['points']['result'] == 'GAP'
    assert t.conditional(result, 1) == 'UNCONFIRMED'
    diff = replace(f, cross=replace(f.cross, height_points=Decimal('-7'), close=Decimal('300')))
    result = run.project(diff, tuple(cases.values()), False)
    assert {i['result'] for i in result['axes'].values()} == {'NEAR', 'FAR'}
    assert result['geometry'] == 'UNRESOLVED'


def test_a9_and_a15_are_one_chart(cases):
    holding = cases['A9']
    result = run.project(holding.factors, tuple(cases.values()), False)
    assert len(result['donors']) == 20
    assert holding.review_identity not in result['donors']
    assert result['volume']['lo'] == Fraction(47713, 53014)
    assert result['volume']['hi'] == 1
    assert [result['scenarios'][k]['volume'] for k in ('95', '97', '99', '100')] == ['GAP'] * 3 + ['OPEN']
    other = replace(holding, review_identity='other_label', near_zero='FAR', actions=())
    assert result == run.project(holding.factors, (*cases.values(), other), False)
    assert result['intent'] is None


def test_early_and_invalid(cases):
    f = cases['A1'].factors
    assert not run.project(f, tuple(cases.values()), True)['donors']
    with pytest.raises(ValueError, match='MARKET'):
        t.probe(f, (), as_of=f.cross.confirmed_at - timedelta(microseconds=1))
    with pytest.raises(ValueError, match='QUANTITY'):
        run.project(replace(f, previous_volume=Decimal('0.2')), (), False)
    assert t.quantities(replace(f, previous_volume=Decimal('50')))['97'] == 49


def test_unchanged_prefixes_and_selection(cases):
    result = run.replay()
    assert len(result['forecasts']) == 54
    assert set(result['visible']) == set(result['selected']) == {
        '2026-01-26T06:30:00+00:00', '2026-03-10T06:45:00+00:00', '2026-03-17T01:45:00+00:00'}
    assert len(result['groups']['volume']) == 9 and not result['groups']['positive']
    assert result['blind_score'] is None and not result['executable']
    seen = {v.factors.trading_day for v in cases.values()}
    for stamp, chart in result['visible'].items():
        day = chart['context'][-1]['trading_day']
        assert day not in seen
        seen.add(day)
        assert stamp == chart['cutoff'] == chart['context'][-1]['bar_end']
        assert all(r['trading_day'] < day for r in chart['daily_context'])
        assert all(r['bar_end'] <= stamp for r in chart['context'])
        assert run.sha256(run.encoded(chart)).hexdigest() == result['forecasts'][stamp]['prefix_sha256']
    for mode, expected in [('held_out', (15, 9, 12)), ('earlier', (11, 6, 8))]:
        counts = result[mode]['counts']
        for group, yes, total in zip(('geometry', 'actual', 'hypothetical'), expected, (18, 12, 16), strict=True):
            assert counts[group] == {'agree': yes, 'abstain': total - yes}


def test_no_answers_or_classifications_in_public_calibration():
    from scripts.research import subing_original_owner17 as batch
    from scripts.research import subing_original_transfer17_review as ui

    page = ui.build()
    assert page == run.read(ui.PAGE, batch.CALIBRATION)
    assert page.count(b'<fieldset>') == 18 and page.count(b'data:image/svg+xml;base64,') == 3
    assert all(raw not in page for raw in (b' checked', b'donors', b'UNCONFIRMED', b'all_others', b'conditional'))
    assert batch.build() == run.read(batch.PAGE, '613e51b16c053c28d70ed6d44cd0185d85155a28bf4a5fbc80967779e81e4d75')


def test_disclosed_short_counts_exclude_pending_05_without_changing_locked_totals():
    from collections import Counter
    from datetime import datetime
    import json
    from scripts.research import subing_original_short_comparison as old
    from scripts.research import subing_original_short17 as new

    selection = json.loads(run.read(old.LOCK, '112b1bbe1ba246b8120354adcfecef7d4f6139f0bec0788e951243286ca584ec'))
    replay = json.loads(run.read(new.REPORT, 'c9aeda56e9800d8e567a528eeeeb9956e26c9851ddf4575f0758c90da5caad36'))
    pending = set()
    for key in selection['body']['selected']:
        _, contract, _, period, stamp = key.split(':', 4)
        pending.add((contract, period, datetime.fromisoformat(stamp)))
    rows = {(r['contract'], r['frequency'], datetime.fromisoformat(r['end'])): r['action']
            for group in replay['cohorts'].values() for r in group['death_events'] if not r['chart_excluded']}
    assert (len(pending), len(rows), len(pending.intersection(rows))) == (8, 107, 3)
    shown = [a for key, a in rows.items() if key not in pending]
    assert Counter(a['research'] for a in shown) == {'OBSERVE': 17, 'NO_OPEN_SHORT': 42, 'WAIT_EVIDENCE': 45}
    assert Counter(a['strict'] for a in shown) == {'NO_OPEN_SHORT': 42, 'WAIT_EVIDENCE': 62}
