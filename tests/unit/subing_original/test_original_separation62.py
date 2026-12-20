from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_separation62 as s


def sample(short=False):
    at = datetime(2024,1,4,3,tzinfo=timezone.utc)

    def bar(f, minutes, ema, close, dif):
        end = at-timedelta(minutes=minutes)
        return dict(phase='OWNED',trading_day='2024-01-04',epoch=1,completed=True,quality='VERIFIED',
                    bar_end=end.isoformat(),confirmed_at=(end+timedelta(microseconds=1)).isoformat(),
                    source=f'{f}-{minutes}',high='102',low='98',close=str(close),ema=str(ema),
                    factor_ready=True,volume='120',dif=dif,dea=0)

    lower = [bar('15m',15,100,100,1 if short else -1),
             bar('15m',0,99 if short else 101,97 if short else 103,-1 if short else 1)]
    streams = {'15m':dict(bars=lower)}
    for f,width in [('30m',30),('60m',60)]:
        streams[f] = dict(bars=[bar(f,width*2,101 if f=='30m' else 99,100,0),
                                bar(f,width,100,97,0),bar(f,0,999,1000,0)])
    return s.e.Tape(dict(product='jm',physical_contract='JM2405',frequencies=streams)),at


def test_scope_and_no_hypothesis(monkeypatch):
    monkeypatch.setattr(s.e.Tape,'judge',lambda *args: pytest.fail('candidate path'))
    tape,at = sample()
    assert s.original(tape,at)['reason']=='A16_OPPOSITE_30M_AND_60M_AVERAGES'
    tape,at = sample(True)
    result = s.original(tape,at)
    assert result['opposite'] and result['gap']=='D3' and result['height']==0
    assert result['action']==result['equal_volume_check']=='WAIT_EVIDENCE'
    tape.rows['15m'][-1].update(half_median={'verdict':'NEAR'},relative04={'verdict':'FAR'})
    assert result==s.original(s.prefix(tape,at),at)
    tape.rows['30m'][1]['close']='101'
    assert s.original(tape,at)['reason']=='A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE'


def test_no_substitution_or_future_upper():
    tape,at = sample(True)
    tape.rows['15m'][-1]['close']='98'
    assert s.original(tape,at)['gap']=='D3_AND_OPENING'
    tape.rows['30m'][1]['confirmed_at']=at.isoformat()
    assert s.original(tape,at)['reason']=='A27_STRICT_PRIOR_ADJACENT_PRICE_REQUIRED'
    tape.rows['15m'][0]['epoch']=2
    with pytest.raises(ValueError,match='LOCAL'):
        s.original(tape,at)


def test_only_fills_contribute_and_unfilled_is_not_zero_return():
    rows = [dict(position=None,status='P7_PRODUCT_NET_LOSS_STREAK',settled=None),
            dict(position='p',status='FILLED',realized=D('-1.32'),terminal=D('1.23'),settled=D('-0.09'))]
    total = s.amounts(rows)
    assert (total['attempts'],total['filled'])==(2,1)
    assert total['realized']+total['terminal']==total['settled']==D('-.09')


def test_monotone_bounds_exclude_target_and_same_contract_and_do_not_interpolate():
    days = {'a':('1','2'),'b':('3','4'),'c':('5','6')}
    target = dict(at='1',contract='b',side='LONG',sign=-1,ratio='1/2',human='NEAR')
    pool = [target,dict(target,at='2',contract='a',ratio='1/3'),
            dict(target,at='3',contract='c',ratio='1/2',human='FAR'),
            dict(target,at='4',contract='a',sign=1),dict(target,at='5',contract='a',side='SHORT')]
    result = s.consensus(target,pool,days,True)
    assert result['donors']==['2'] and result['verdict']=='UNDECIDED'
    assert s.consensus(target,pool,days,False)['verdict']=='FAR'
    assert s.consensus(dict(target,ratio='2/6'),pool,days,True)['verdict']=='NEAR'
    pool[1]['ratio']='1/2'
    assert s.consensus(target,pool,days,False)['verdict']=='CONFLICT'
    assert s.consensus(target,[target],days,False)['verdict']=='NO_DONOR'


@pytest.mark.skipif(not s.OUTPUT.is_dir(),reason='Requires the local offline separation run')
def test_offline_drill_down_matches_seals():
    import json
    from scripts.research import subing_adaptive_report62 as report
    table, rows = json.loads(report.data())
    assert [cost[-1][4] for cost in table]==['+21,027.75','-91,979.14']
    assert len(rows)==1379 and sum(x[4]=='待判近零' for x in rows)==518
    assert [sum(x[i].startswith('成交') for x in rows) for i in (6,7)]==[238,196]
    assert sum(x[5]=='推近' for x in rows)==92
