from datetime import date, datetime
from types import SimpleNamespace

from scripts.research import subing_adaptive_recheck70 as audit


def test_inside_rechecks_identify_each_failed_vwap_predicate():
    anchor = dict(low=audit.D(98),high=audit.D(115))
    first = dict(close=audit.D(105),vwap=audit.D(106),width=15)
    second = dict(close=audit.D(110),vwap=audit.D(107),width=15)
    opinion = audit.opinion([anchor,first,second],'LONG')
    assert opinion['comparison'] == 'PRICE_ONLY_RECHECK'
    assert [k for k,val in opinion['tests'].items() if not val] == ['prior_above_vwap']
    first['vwap'], second['vwap'] = audit.D(103),audit.D(102)
    assert audit.opinion([anchor,first,second],'LONG')['tests']['vwap_rises'] is False
    second['vwap'] = audit.D(104)
    assert audit.opinion([anchor,first,second],'LONG')['comparison']=='BOTH_RECHECK'
    second['close'] = audit.D(115)
    assert audit.opinion([anchor,first,second],'LONG')['first_exit'] is None
    second.update(close=audit.D('115.5'),at='strict')
    assert audit.opinion([anchor,first,second],'SHORT')['first_exit']=='strict'


def test_prefix_aggregation_keeps_trading_day_vwap_and_never_learns_future_bad_amount():
    base = datetime.fromisoformat('2026-02-03T21:00:00+08:00')
    day = date(2026,2,4)
    windows = (SimpleNamespace(start=base,end=base+30*audit.MINUTE,trading_day=day),
               SimpleNamespace(start=base+12*60*audit.MINUTE,end=base+12*60*audit.MINUTE+15*audit.MINUTE,
                               trading_day=day))
    how_many = (30,15)
    rows = []
    values = []
    for window,num in zip(windows,how_many,strict=True):
        for i in range(1,num+1):
            at = window.start+i*audit.MINUTE
            bar = SimpleNamespace(bar_end=at,low=audit.D(99),high=audit.D(102),close=audit.D(101),
                                  volume=audit.D(2),open=audit.D(100),source_identity=str(at))
            fact = SimpleNamespace(multiplier=audit.D(10))
            rows.append(SimpleNamespace(execution=SimpleNamespace(bar=bar,facts=fact)))
            values.append('2000')
    values[-1] = '1'
    cut = base+30*audit.MINUTE
    full = audit.aggregate(windows,rows,values)
    clipped = audit.aggregate(windows,rows[:30],values[:30],cut=cut)
    assert full[cut]==clipped[cut]
    assert full[cut]['turnover']==audit.D(60000)
    assert full[cut]['vwap']==audit.D(100)
    assert full[windows[1].end]['vwap'] is None
    assert full[windows[1].end]['gap']==windows[1].end
