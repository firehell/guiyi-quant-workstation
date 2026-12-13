from decimal import Decimal as D
from fractions import Fraction

import pytest

from scripts.research import subing_adaptive_contraction75 as c
from tests.unit.subing_original.test_adaptive_excursion65 import _bars, _target


def make_model(bars):
    return c.ContractionTape(bars,contract='JM2505',frequency='15m')


def test_wave_uses_both_completed_ends_and_earliest_equal_peak():
    bars = _bars(6)
    bars[1]['dif'] = bars[4]['dif'] = '-17'
    bars[5]['dif'] = '500'
    previous = dict(at=bars[1]['bar_end'], known_at=bars[1]['confirmed_at'], source=bars[1]['source'])
    target = dict(at=bars[5]['bar_end'])
    result = c.wave(previous,target,bars[1:5],0)
    assert result['start']==bars[1]['bar_end'] and result['last_bar']==bars[4]['bar_end']
    assert result['count']==4 and result['peak']==D(17)
    assert result['peak_source']==bars[1]['source'] and result['last_known_at']<target['at']
    bars[4]['confirmed_at'] = target['at']
    assert c.wave(previous,target,bars[1:5],0) is None


def test_historical_ratios_are_causal_and_target_never_scales_itself():
    bars = _bars(70)
    bars[22].update(dif='99',dea='100')
    model = make_model(bars)
    assert model.evaluate(_target(bars,21))['reason']=='CONTRACTION75_FEWER_THAN_20_PRIOR_WAVE_RATIOS'
    cross = _target(bars,22)
    measured = model.evaluate(cross)
    assert measured['verdict']=='FAR' and measured['count']==20
    assert measured['scale']=='25/24'
    assert measured['wave']['peak']==D(6) and measured['wave']['last_bar']==bars[21]['bar_end']
    assert Fraction(measured['ratio'])==abs(Fraction(cross['height']))/6
    assert measured['last_reference']==bars[21]['confirmed_at']<cross['bar_end']
    assert measured==make_model(bars[:23]).evaluate(cross)
    assert model.evaluate(cross,as_of=cross['bar_end'])['reason']=='CONTRACTION75_TARGET_NOT_YET_CONFIRMED'


@pytest.mark.parametrize('break_kind',['quality','epoch','same_clock'])
def test_retains_no_preceding_ratios_across_continuity_breaks(break_kind):
    bars = _bars(70)
    if break_kind=='quality':
        bars[39]['quality']='UNKNOWN'
    elif break_kind=='epoch':
        for bar in bars[40:]:
            bar['epoch']=1
    else:
        bars[39]['confirmed_at']=bars[40]['bar_end']
    model=make_model(bars)
    first=model.evaluate(_target(bars,41))
    assert first['wave'] is None and first['count']==0
    last=model.evaluate(_target(bars,62))
    assert last['count']==20 and last['first_reference_at']==bars[42]['bar_end']
    assert last['last_reference']==bars[61]['confirmed_at']


@pytest.mark.skipif(not (c.gate.OUTPUT/(c.contrast.GATE_REVIEW+'.json')).is_file(),
                    reason='Requires the fixed local opened market and answer archives')
def test_market_first_seals_and_review_counts(tmp_path):
    result=c.study(tmp_path)
    record=c.chain.read(result.parent,result.stem)
    assert record['signals']=='d37e674509837cb9a96fe1e01290137ca298edc6c99c0faf46b99567db279a15'
    assert record['scale']=='7337eab3104cbae1c36b5c2c99aa6b81c2771d79cd5c4f77bff715756a2f0ca0'
    assert record['market']=='d9afb0bf12a903cd7b5b87ca9c7b0567b5cb8d7148cf716774821bea30b51b01'
    market=c.chain.read(result.parent/'market',record['market'])
    assert len(market['rows'])==1379 and all('human' not in row for row in market['rows'])
    assert len(record['geometry']['rows'])==27 and len(record['actions']['rows'])==35
    assert sum(r['answers']['original']['equal'] is not None for r in record['actions']['rows'])==32
    assert len(record['actions']['legacy'])==23
