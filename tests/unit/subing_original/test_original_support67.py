from datetime import datetime,timedelta
from itertools import combinations
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_support67 as s


def chart(day,at,contract='JM2605',known=None):
    return SimpleNamespace(trading_day=day,cross=SimpleNamespace(contract=contract,scope='LONG',
                           bar_end=at,confirmed_at=known or at))


def test_exclusion_is_whole_chart_then_whole_day_then_strictly_earlier():
    at = datetime.fromisoformat('2026-01-20T02:00:00+00:00')
    now = chart('2026-01-20',at)
    previous = at-timedelta(days=1)
    earlier = chart('2026-01-19',previous)
    for donor,keep in ((now,(True,False,False,False)),
                       (chart('2026-01-20',at-timedelta(minutes=15)),(True,True,False,False)),
                       (chart('2026-01-21',at+timedelta(days=1)),(True,True,True,False)),
                       (chart('2026-01-19',previous,known=at),(True,True,True,False)),
                       (earlier,(True,True,True,True))):
        assert tuple(s.retain(now,donor,lane) for lane in s.LANES)==keep
    with pytest.raises(ValueError,match='LANE'):
        s.retain(now,now,'guess')


@pytest.mark.parametrize('groups', [[],[set(),set()],[{'a','b'},{'a'},{'b'},set()],
                        [{'a','b'},{'a','c'},{'b','c'},{'c','d'},{'e'}]])
def test_exact_cover_reports_unreachable_and_single_removals(groups):
    rows = [g for g in groups if g]
    names = sorted(set().union(*rows))
    brute = next(c for n in range(len(names)+1) for c in combinations(names,n) if all(g.intersection(c) for g in rows))
    result = s.coverage(groups)
    assert result['minimum_cover']==brute
    assert result['total']==len(groups) and result['supported']==len(rows)
    assert result['survives_any_single_removal']==sum(len(g)>=2 for g in rows)
    assert result['supported_after_removal']=={n:sum(g!={n} for g in rows) for n in names}


def test_uncertainty_is_neither_implicit_wait_match_nor_unlabelled_result():
    assert s.score('WAIT_OPENING_RANGE','OBSERVE')=='ABSTAIN'
    assert s.score('UNPROVEN','NEAR')=='ABSTAIN'
    assert s.score('OPEN_LONG',None) is None
    assert s.score('OPEN_LONG','OBSERVE')=='DIFFERENCE'
    assert s.score('OPEN_LONG','OPEN_LONG')=='MATCH'


def test_whole_contract_and_one_chart_are_different_exclusions():
    def anchor(name,k):
        return SimpleNamespace(anchor=SimpleNamespace(identity=name,market=SimpleNamespace(contract=k)))
    a,b,c = anchor('A','JM2501'),anchor('B','JM2501'),anchor('C','JM2605')
    sets = dict(s.exclusions((a,b,c),'JM2501'))
    assert sets['chart/A']==(b,c)
    assert sets['contract/JM2501']==sets['other_contracts']==(c,)
    assert sets['contract/JM2605']==(a,b)


def test_reference_clocks_and_original_model_on_local_sources():
    if not s.c.MODEL.is_file() or not (s.rules.OUTPUT/(s.LABELS+'.json')).is_file():
        pytest.skip('Local entry model and review archives required')
    anchors = s.reviews()
    assert len(anchors)==25
    assert all(a.known_by>a.anchor.market.confirmed_at for a in anchors)
    legacy = s.refit()
    assert len(legacy)==35
    assert [sum(x['lanes'][k]['result']['status']=='OPEN' for x in legacy.values())
            for k in s.LANES]==[11,9,9,6]


def test_answer_received_after_target_can_explain_but_not_authorize_a5():
    if not (s.rules.OUTPUT/(s.LABELS+'.json')).is_file() or not (s.OUTPUT/(s.FIRST+'.json')).is_file():
        pytest.skip('Local chart and decision archives required')
    anchors = s.reviews()
    labels = s.read(s.rules.OUTPUT,s.LABELS)
    technical = s.read(s.rules.OUTPUT/'technical',labels['technical'])
    chart, = (r for r in technical['rows'] if r['ids']==['A5'])
    market = chart['market']
    prior = [dict(bar=dict(product='jm',contract=market['contract'],frequency=k,bar_end=v['at'],
                           confirmed_at=v['known'],source_identity=v['source'],role='EMA_SIDE',side=None),
                  slope=v['slope'],close_minus_average=v['close_minus_average']) for k,v in chart['upper'].items()]
    facts = s.restore._restore(dict(facts=dict(market=market,prior=prior,side='LONG',basis='EMA21')))
    opening = SimpleNamespace(**chart['opening'])
    target = s.read(s.OUTPUT,s.FIRST)['rows'][market['bar_end']]
    for mode in s.MODES:
        assert s.base.h.c.short._wire(s.classify(facts,opening,anchors,mode))==target['lanes'][mode]
    assert target['lanes']['historical']['action']=='WAIT_EVIDENCE'
    assert target['lanes']['review']['near']==['A28','A33','A34']
    assert target['lanes']['same_contract']['action']=='WAIT_EVIDENCE'
