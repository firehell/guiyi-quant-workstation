from datetime import timedelta
from decimal import Decimal as D
import json

import pytest

from scripts.research import subing_adaptive_level68 as a
from tests.unit.subing_original.test_adaptive_excursion65 import _bars, _target


def _tape(bars):
    return a.LevelTape(bars,contract='JM2505',frequency='15m')


def test_all_preceding_completed_candles_count_even_without_prior_crosses():
    rows = _bars(30)
    for row in rows[:25]:
        row['dif'] = '4'
    rows[25]['dif'] = '6'
    cross = _target(rows,25)
    result = _tape(rows).evaluate(cross)
    assert result['scale']==D(4) and result['height']==D(5) and result['verdict']=='FAR'
    assert result['count']==25 and result['last_reference']==rows[24]['confirmed_at']<cross['bar_end']
    assert result['first_reference_at']==rows[0]['bar_end']
    assert result==_tape(rows[:26]).evaluate(cross)
    assert _tape(rows).evaluate(cross,as_of=cross['bar_end'])['reason']=='LEVEL68_TARGET_NOT_YET_CONFIRMED'


def test_minimum_and_inclusive_median_and_zero_scale():
    rows = _bars(27)
    tape = _tape(rows)
    wait = tape.evaluate(_target(rows,19))
    assert wait['count']==19 and wait['reason']=='LEVEL68_FEWER_THAN_20_PRIOR_CANDLES'
    at_limit = tape.evaluate(_target(rows,20))
    assert (at_limit['count'],at_limit['scale'],at_limit['height'],at_limit['verdict'])==(20,D(5),D(5),'NEAR')
    rows = [dict(row,dif='0',dea='1') for row in rows[:24]]
    rows[-1]['dif'] = '2'
    zero = _tape(rows).evaluate(_target(rows,23))
    assert zero['scale']==0 and zero['reason']=='LEVEL68_ZERO_DIF_MEDIAN'


@pytest.mark.parametrize('break_type',['quality','epoch','late'])
def test_no_previous_quality_segment_borrowed(break_type):
    bars = _bars(55)
    if break_type=='quality':
        bars[25]['quality'] = 'UNKNOWN'
    elif break_type=='epoch':
        for bar in bars[26:]:
            bar['epoch'] = 1
    else:
        bars[25]['confirmed_at'] = bars[26]['bar_end']+timedelta(microseconds=1)
    result = _tape(bars).evaluate(_target(bars,45))
    assert result['count']==19 and result['first_reference_at']==bars[26]['bar_end']
    a._verify_prefix([a._candle(r) for r in bars],45,result)


def test_frozen_market_prefix_and_answered_cohort(tmp_path):
    pin = a.seal_market(tmp_path)
    assert pin.stem=='3556aff14b46393cc483b79a76047a978010440400cce440b2bdff90a76c9905'
    market = json.loads(pin.read_bytes())
    assert len(market['rows'])==1379 and len(market['cuts'])==30
    assert market['by_axis']['POS']['geometry']=={'FAR':301,'NEAR':338}
    assert market['by_axis']['NEG']['geometry']=={'FAR':378,'NEAR':362}
    reviewed = a.review(pin.stem,tmp_path)
    assert reviewed.stem=='6d40fae888a664b02c204c6dc26d0ea5b90e82386a8141199b07548979d00df7'
    answered = json.loads(reviewed.read_bytes())
    assert answered['a33']['target']['count']==3283 and answered['a33']['target']['scale']=='4.0724'
    assert answered['geometry']['groups']['jm15']['level68']=={'FAR/FAR':5,'NEAR/NEAR':11,'NEAR/FAR':11}
    assert all(r['level68']['action']==r['rank59']['action'] for r in answered['actions']['rows'])
