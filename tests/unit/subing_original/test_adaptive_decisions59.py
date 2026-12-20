import pytest
from scripts.research import subing_adaptive_decisions59 as d
from scripts.research import subing_adaptive_report59 as view


def test_opening_unknown_is_not_explicit_agreement():
    facts = dict(gate=d.GEOMETRY,base='WAIT_EVIDENCE',range_reason='P18_UNPROVEN')
    row = dict(facts=facts,key=['LONG'],actual='OBSERVE',human_geometry='NEAR',model=d.project(facts,'LONG','NEAR'))
    score = d.score([row],'model','actual')
    assert score['exact']==score['range_unproven']==1 and score['explicit']==0
    assert d.project(facts,'LONG','FAR')['action']=='DO_NOT_OPEN'


def test_geometry_may_never_override_the_direction_veto():
    facts = dict(gate='A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE',base='DO_NOT_OPEN',range_reason='P17_RANGE_EXIT_CONFIRMED')
    assert d.project(facts,'SHORT','NEAR')['action']=='DO_NOT_OPEN'
    with pytest.raises(ValueError,match='CHOICE'):
        d.project(facts,'SHORT','UNKNOWN')


def test_all_35_bound_actions_and_partial_bounds():
    out = view.acct.d.read(d.OUTPUT,view.DECISIONS)
    assert len({tuple(x['key']) for x in out['rows']})==35
    assert out['volume']==d.ceiling(out['rows']) and out['volume']['constant_action_cap']==57
    for method in d.METHODS:
        assert d.score(out['rows'],method,'actual')==out['summary']['all']['actual'][method]
    assert out['summary']['all']['actual']['rank59']['explicit']==19
    assert out['summary']['v']['actual']['rank59']['exact']==2
    assert all(u['known']<x['key'][4] for x in out['rows'] for u in x['facts']['upper'].values())


def test_original_v_answers_must_remain_bound():
    row = view.acct.d.read(d.OUTPUT,view.DECISIONS)['rows'][0]
    key = tuple(row['key'])
    archive = d.a.archive._read(*d.a.archive.SOURCES[39])
    v = archive['items'][row['cases'][0]]
    assert key[1]==v['contract']
    with pytest.raises(ValueError,match='V_FROZEN'):
        d.verify_frozen(dict(row['facts'],local_slope=None),v)
