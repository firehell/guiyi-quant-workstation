from decimal import Decimal as D
from fractions import Fraction as F

import pytest

from scripts.research import subing_adaptive_swing78 as s
from tests.unit.subing_original.test_adaptive_excursion65 import _bars, _target


def tape(bars):
    return s.SwingTape(bars,contract='JM2505',frequency='15m')


def test_last_sealed_swing_counts_both_crossing_roots_and_never_the_target():
    rows = _bars(60)
    rows[23].update(dif='99',dea='98')
    model = tape(rows)
    earlier = model.evaluate(_target(rows,22))
    assert earlier['reason']=='SWING78_FEWER_THAN_20_PRIOR_SWING_RATIOS' and earlier['count']==19
    cross = _target(rows,23)
    result = model.evaluate(cross)
    assert result['wave']['count']==2 and result['wave']['peak']==D(6)
    assert result['wave']['start']==rows[21]['bar_end']
    assert result['closing_cross']==result['wave']['last_bar']==rows[22]['bar_end']
    assert result['closing_cross_known']==result['last_reference']==rows[22]['confirmed_at'] < rows[23]['bar_end']
    assert F(result['scale'])==F(5,6) and F(result['ratio'])==abs(F(cross['height']))/6
    assert result['verdict']=='FAR' and result==tape(rows[:24]).evaluate(cross)
    assert model.evaluate(cross,as_of=cross['bar_end'])['verdict']=='UNPROVEN'
    unchanged=tape(_bars(60)).evaluate(_target(_bars(60),23))
    assert unchanged['ratio']==unchanged['scale']=='5/6' and unchanged['verdict']=='NEAR'


@pytest.mark.parametrize('gap',['quality','epoch','equal_clock'])
def test_closed_swing_and_past_ratios_restart_after_a_quality_break(gap):
    rows = _bars(70)
    if gap=='quality':
        rows[39]['quality']='UNKNOWN'
    elif gap=='epoch':
        for row in rows[40:]:
            row['epoch']=1
    else:
        rows[39]['confirmed_at']=rows[40]['bar_end']
    model=tape(rows)
    rejected=model.evaluate(_target(rows,42))
    assert rejected['reason']=='SWING78_NO_PRECEDING_CLOSED_SWING'
    assert rejected['wave'] is None and rejected['count']==0
    ready=model.evaluate(_target(rows,63))
    assert ready['first_reference_at']==rows[43]['bar_end'] and ready['count']==20
    assert ready['closing_cross_known']<rows[63]['bar_end']


def test_holdout_ceiling_only_enumerates_thresholds_inside_training_bracket():
    held=[(F(2),'NEAR'),(F(4),'FAR'),(F(3),'FAR'),(F(7,2),'NEAR')]
    assert s.feasible_ceiling(held,F(2),F(4))==3


@pytest.mark.skipif(not (s.contraction.OUTPUT/(s.REVIEW75+'.json')).is_file(),
                    reason='Requires the fixed local opened market and answer archives')
def test_archived_full_prefix_and_whole_month_exclusion(tmp_path):
    result=s.study(tmp_path)
    assert result.stem=='f2ce948d6282dc8ba04ba9cd9cafaa597e5bbdfb66d2d610ba73d3e548a3d66c'
    report=s.chain.read(result.parent,result.stem)
    assert report['market']=='0140f730d57747f38fd70368149c048df0074da931488ec5462db93a29c8d53b'
    assert report['geometry']['counts']==[['FAR','FAR',5],['NEAR','FAR',9],['NEAR','NEAR',13]]
    assert len(report['actions']['rows'])==35 and len(report['actions']['legacy'])==23
    month=report['independent_month']
    assert not month['leave_month_ceilings']
    assert month['summary']['leave_month']['ratio']['reasons']=={
        'INFEASIBLE_THRESHOLDS':8,'MISSING_FAR_CLASS':3,'NO_SCALED_DONORS':16}
    for row in month['rows']:
        for modes in row['modes'].values():
            for decision in modes.values():
                assert all(x['contract']!=row['key'][1] for x in decision['donors'])
