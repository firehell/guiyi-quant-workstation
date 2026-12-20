from datetime import timedelta
from decimal import Decimal as D
import json

import pytest

from scripts.research import subing_adaptive_owned69 as a
from tests.unit.subing_original.test_adaptive_excursion65 import _bars,_target


def _stream(n=50, first=21):
    return [dict(row,phase='OWNED' if i>=first else 'LISTING_PREFIX',trading_day='2025-01-02')
            for i,row in enumerate(_bars(n))]


def _model(rows):
    return a.OwnedTape(rows,contract='JM2505',frequency='15m')


def test_warmup_remains_in_cross_geometry_but_never_supplies_a_reference():
    bars = _stream()
    model = _model(bars)
    first = model.evaluate(_target(bars,21))
    assert first['height']==D(5) and first['previous_source']==bars[20]['source']
    assert first['count']==0 and first['excluded_count']==20 and first['verdict']=='UNPROVEN'
    expected = model.evaluate(_target(bars,41))
    assert (expected['count'],expected['scale'],expected['verdict'])==(20,D(5),'NEAR')
    assert expected['first_reference_at']==bars[21]['bar_end']
    assert expected['last_reference']==bars[40]['confirmed_at']
    assert expected==_model(bars[:42]).evaluate(_target(bars,41))


@pytest.mark.parametrize('gap',['quality','epoch','late'])
def test_ownership_does_not_allow_crossing_a_quality_or_timing_discontinuity(gap):
    bars = _stream()
    if gap=='quality':
        bars[34]['completed'] = False
    elif gap=='epoch':
        for bar in bars[35:]:
            bar['epoch'] = 1
    else:
        bars[34]['confirmed_at'] = bars[35]['bar_end']+timedelta(microseconds=1)
    model = _model(bars)
    expected = model.evaluate(_target(bars,49))
    assert expected['first_reference_at']==bars[36]['bar_end']
    assert expected['count']==13 and expected['excluded_count']==0 and expected['verdict']=='UNPROVEN'
    a._verify_prefix(model,expected,lambda row:row['phase']=='OWNED')


def test_market_and_fixed_answered_cohort_reproduce(tmp_path):
    market = a.seal_market(tmp_path)
    assert market.stem=='761009db63c2a7486d0b94343cb7a710bbe4dd475ca9acfb5cfed786658b9608'
    result = json.loads(market.read_bytes())
    assert result['summary']['geometry']=={'NEAR':651,'FAR':528,'UNPROVEN':200}
    assert len(result['cuts'])==30 and len(result['rows'])==1379
    scored = a.review(market.stem,tmp_path)
    assert scored.stem=='a6a9be4c603ec5fc9a54d89ae24992e698119fd691ba3dccf727ab812174ca06'
    answers = json.loads(scored.read_bytes())
    assert answers['a33']['view']['count']==11 and answers['a33']['view']['excluded_count']==278
    assert answers['a33']['observed_owned_median']=='4.805586339817922'
    assert all(case['view']['verdict'] in (case['rank59_view']['verdict'],'UNPROVEN') for case in answers['cases'])
