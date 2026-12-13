from datetime import date, datetime
from types import SimpleNamespace

from scripts.research import subing_adaptive_discipline69 as study


def make_day(first_vwap, second_vwap):
    d, start = date(2025,12,24), datetime.fromisoformat('2025-12-23T21:15:00+08:00')
    width = study.discipline.p18.MINUTES_15
    tick = study.discipline.TICK
    ends = start+width, start+2*width
    anchor = study.discipline.p17.OpeningRange('jm','JM2605',d,study.D('98'),study.D('108'),start+tick,
                                              'open',ends)
    closes = tuple(study.discipline.p17.RangeClose('JM2605',d,'15m',end,end+tick,study.D(close),'price')
                   for end,close in zip(ends,('104','105'),strict=True))
    vwap = tuple(study.discipline.p18.VWAPClose('JM2605',d,end,end+tick,val,'money',width)
                 for end,val in zip(ends,(first_vwap,second_vwap),strict=True))
    return study.discipline.Day(anchor,closes,vwap,())


def test_frozen_pattern_comparison_can_discriminate_without_a_label():
    assert study.compare_inside(make_day(study.D(100),study.D(101)),2) == 'BOTH_RECHECK'
    assert study.compare_inside(make_day(study.D(101),study.D(100)),2) == 'PRICE_ONLY_RECHECK'
    assert study.compare_inside(make_day(study.D(101),None),2) == 'VWAP_UNPROVEN'
    assert study.compare_inside(make_day(study.D(100),study.D(101)),1) == 'TWO_FULL_LINES_UNPROVEN'


def test_price_witness_survives_an_invalid_turnover_minute():
    day = make_day(study.D(100),study.D(101))
    trading_day = day.opening.trading_day
    first_end = day.opening.known_at-study.discipline.TICK
    width = study.discipline.MINUTE
    bars, amounts = [], []
    for i in range(3):
        at = first_end + i*width
        lower, close, higher = ('99','100','101') if i == 0 else (
            ('96','100','102') if i == 1 else ('96','97','100'))
        bar = SimpleNamespace(bar_end=at,low=study.D(lower),close=study.D(close),high=study.D(higher),
                              source_identity=f'source{i}',volume=study.D(1),physical_contract='JM2605',
                              trading_day=trading_day)
        execution = SimpleNamespace(bar=bar,facts=SimpleNamespace(multiplier=study.D(10)))
        bars.append(SimpleNamespace(execution=execution,received_at=at,facts_known_at=at-width))
        amounts.append('1000' if i==0 else '1')
    session = SimpleNamespace(start=first_end-15*width,end=first_end+30*width)
    wick, close, counts, pressure, anchor = study.minute_checks(day,bars,amounts,session,owner='JM2605')
    assert anchor[0] == study.D(100)
    assert wick == first_end+width and close == first_end+2*width
    assert counts['FIRST_15','vwap_verified'] == 1
    assert counts['MINUTES_16_TO_20','completed'] == 2
    assert counts['MINUTES_16_TO_20','vwap_verified'] == 0
    assert not pressure
