from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_local85 as local


ORIGIN = datetime(2025,1,9,1,0,tzinfo=timezone.utc)
STEP = timedelta(minutes=15)
TICK = timedelta(microseconds=1)


def _bars(levels):
    return [dict(bar_end=ORIGIN+i*STEP, confirmed_at=ORIGIN+i*STEP+TICK, source=f'market-{i}',
                 contract='JM2505', frequency='15m', quality='VERIFIED', completed=True, epoch=0,
                 dif=str(level+(-1 if i%2==0 else 1)), dea=str(level))
            for i,level in enumerate(levels)]


def _target(rows, i):
    row,before = rows[i],rows[i-1]
    return dict(physical_contract='JM2505',frequency='15m',bar_end=row['bar_end'],
                confirmed_at=row['confirmed_at'],source=row['source'],direction='LONG' if i%2 else 'SHORT',
                height=str((D(row['dea'])+D(before['dea']))/2))


def _tape(rows):
    return local.LocalTape(rows,contract='JM2505',frequency='15m')


@pytest.mark.parametrize(('target','expected'), [
    ('-1','NEAR'), ('-7','FAR'), ('-2','MIDDLE'), ('6','MIDDLE'), ('4','MIDDLE')])
def test_two_strict_magnitude_bounds_including_ties(target, expected):
    verdict, _, bounds = local.classify(D(target),(D('-2'),D('6')))
    assert verdict==expected and bounds=={'lower':D(2),'upper':D(6)}
    assert local.classify(D(2),(D(2),D(-2)))[0]=='MIDDLE'


def test_last_two_strictly_prior_selected_without_axis_or_direction_filter():
    rows = _bars((-8,4,4,2,100,20,2))
    target = _target(rows,3)
    result = _tape(rows).evaluate(target)
    assert result==_tape(rows[:4]).evaluate(target)
    assert result['verdict']=='MIDDLE' and result['height']==D(3)
    refs = result['references']
    assert [(r['direction'],r['height']) for r in refs]==[('LONG',D(-2)),('SHORT',D(4))]
    assert result['count']==2 and result['first_reference_at']==rows[1]['bar_end']
    assert result['last_reference']==rows[2]['confirmed_at']<target['bar_end']
    assert result['source']==local.payload_hash({k:v for k,v in result.items() if k!='source'})
    assert _tape(rows).evaluate(target,as_of=target['bar_end'])['reason']=='LOCAL85_TARGET_NOT_YET_CONFIRMED'
    assert _tape(rows).evaluate(dict(target,source='foreign'))['reason']=='LOCAL85_TARGET_SOURCE_OR_HEIGHT_MISMATCH'


@pytest.mark.parametrize('break_kind', ['quality','epoch','clock'])
def test_no_borrowing_an_old_cross_across_quality_epoch_or_confirmation_gap(break_kind):
    rows = _bars((0,1,2,3,4,5))
    if break_kind=='quality':
        rows[2]['quality']='UNKNOWN'
    elif break_kind=='epoch':
        for row in rows[3:]:
            row['epoch']=1
    else:
        rows[2]['confirmed_at']=rows[3]['bar_end']
    result=_tape(rows).evaluate(_target(rows,5))
    assert result['verdict']=='UNPROVEN' and result['reason']=='LOCAL85_FEWER_THAN_TWO_PRIOR_CROSSES'
    assert [r['source'] for r in result['references']]==[rows[4]['source']]


def test_middle_keeps_a27_and_only_changes_the_original_geometry_branch():
    blocked = dict(first='A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE',geometry_options={'UNPROVEN':'DO_NOT_OPEN'})
    assert local.project_action(blocked,'MIDDLE')=='DO_NOT_OPEN'
    eligible = dict(first=local.answered.gate.GEOMETRY,
                    geometry_options={'NEAR':'WAIT_OPENING_RANGE','FAR':'DO_NOT_OPEN','UNPROVEN':'WAIT_EVIDENCE'})
    assert local.project_action(eligible,'MIDDLE')=='OBSERVE'
    assert local.project_action(eligible,'NEAR')=='WAIT_OPENING_RANGE'


@pytest.mark.skipif(not (local.answered.OUTPUT/(local.CASES79+'.json')).is_file(),
                    reason='Requires the fixed opened market and answered receipts')
def test_fixed_54_uncropped_and_cropped_receipts(tmp_path):
    output=local.study(tmp_path)
    assert output.stem=='b74beb3b0766058eaed237736df324be02d4003c3055ce6fab6dc10c1f6f2da8'
    report=local.archive.anchor67.read(tmp_path,output.stem)
    assert report['market']=='367b4d4ba0bfa2936837b98f6423cc691da628703d585a89f132c427e9f43759'
    market=local.archive.anchor67.read(tmp_path/'market',report['market'])
    assert len(market['rows'])==54 and all('human' not in r for r in market['rows'])
    assert report['cohorts']['jm15']['all']['verdict']['matrix']==[
        ['FAR','FAR',4],['FAR','MIDDLE',1],['NEAR','FAR',6],['NEAR','MIDDLE',11],['NEAR','NEAR',5]]
    assert report['a33']['verdict']=='MIDDLE'
    assert report['actions']['reports']['all']['revised']['union']['counts']==dict(n=80,rank59=49,local=37)
