from dataclasses import replace

import pytest

from scripts.research import subing_original_origin98 as origin

clock,minutes = origin.clock,origin.minutes


@pytest.fixture(scope='module')
def fixed_segment():
    pin = minutes.PINS['2023']
    if not (minutes.OUTPUT/f'{pin}.json').is_file():
        pytest.skip('local market data required')
    entry = minutes.inspect(pin)['entries'][0]
    body = minutes.load(minutes.OUTPUT/'segments',entry['payload'],compressed=True)
    assert minutes.validate(body)['status']=='CANONICAL_MATCH'
    index,_ = clock.protocol()
    link = index['windows']['2023']['receipts'][0]
    segment = clock.inv.profiles._local_segment('2023',link)
    days = clock.load_days()[link['sha256']]
    return body,days,origin.receipt(body,days),segment['frequencies']


def test_real_replay_uses_1m_only_for_derived_periods(fixed_segment):
    body,days,bars,series = fixed_segment
    assert body['target']['contract']=='JM2305' and len(days)==len(body['days'])
    for f in clock.FREQUENCIES:
        count = origin.check_factor(f,series[f]['bars'],bars.get(f,()))
        assert count==series[f]['owned_expected']
    with pytest.raises(ValueError,match='EXCESS'):
        origin.check_factor('1d',series['1d']['bars'],bars['60m'])


@pytest.mark.parametrize('bad',['turnover','volume','short','factor'])
def test_reject_silent_market_drift(fixed_segment,bad):
    _,_,bars,series = fixed_segment
    stock = list(bars['30m'])
    rows = list(series['30m']['bars'])
    if bad=='short':
        stock.pop()
    elif bad=='factor':
        rows[-1] = dict(rows[-1],dif=rows[-1]['dif']+1)
    else:
        stock[0] = replace(stock[0],**{bad:getattr(stock[0],bad)+1})
    with pytest.raises(ValueError,match='ORIGIN98'):
        origin.check_factor('30m',rows,stock)


def test_old_leg_cannot_enter_rank1_rebuild(fixed_segment):
    body,days,_,_ = fixed_segment
    with pytest.raises(ValueError,match='ACTIVE'):
        origin.receipt(dict(body,target=dict(body['target'],role='outgoing')),days)
    with pytest.raises(ValueError,match='MINUTE_CLOCK'):
        origin.receipt(dict(body,target=dict(body['target'],contract='JM2309')),days)
