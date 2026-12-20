from fractions import Fraction as F

import pytest

from scripts.research import subing_original_misses99 as m


def test_exact_linear_cross_includes_strict_change_direction():
    a,b = dict(dif='2',dea='3'),dict(dif='4',dea='3')
    assert m.exact_cross(a,b)==(F(3),F(1,2),'LONG')
    assert m.exact_cross(b,a)==(F(3),F(1,2),'SHORT')
    with pytest.raises(ValueError,match='NOT_CROSS'):
        m.exact_cross(a,a)


def test_partial_order_excludes_ties_and_incomparable_mixed_coordinates():
    assert m._dominance([(F(1),F(1)),(F(1),F(2)),(F(2),F(2)),(F(3),F(1)),(F(3),F(3))],
                        F(2),F(2))==(2,1)
    far = dict(zip(m.AXES,('1','2','3'),strict=True))
    assert m.dominates(dict(far,median_ratio='4'),far)
    assert not m.dominates(dict(far,rms_squared_ratio='1'),far)


def test_independent_rms_formula_matches_archived_model_coefficients():
    prefix = [dict(close=str(i+100)) for i in range(27)]
    for u in (F(0),F(1,3),F(1,2),F(1)):
        assert m._rms(prefix,u)==m.vote.rms92.energy(u)


@pytest.mark.skipif(not (m.vote.OUTPUT/f'{m.SCORE98}.json').is_file(),
                    reason='Requires local fixed historical archives')
def test_full_fixed_seven_has_one_answered_open_and_rereads_formulae(tmp_path,monkeypatch):
    monkeypatch.setattr(m,'OUTPUT',tmp_path)
    result = m.io.read(tmp_path,m.study())
    assert {names[0] for names in result['misses']}=={'A33','A28','A34','A13a','A7a','ZERO-B','A8'}
    assert result['same_group_median']=={'FAR':7} and result['hard']=={'D3':5,'D3_AND_OPENING':2}
    assert len(result['witnesses'])==13 and all(w['far_also_unanimous'] for w in result['witnesses'])
    assert not any(w['dominates_all'] for w in result['witnesses'])
    misses = [r for r in result['rows'] if r['case_ids'] in result['misses']]
    a8, = [r for r in misses if r['gates']['check_actions'] is not None]
    assert a8['case_ids']==['A8']
    assert [(r['lane'],r['revised'],r['geometry_far'],r['geometry_near']) for r in a8['gates']['check_actions']]==[
        ('actual','OPEN_LONG','DO_NOT_OPEN','OPEN_LONG'),('equal','OPEN_LONG','DO_NOT_OPEN','OPEN_LONG')]
