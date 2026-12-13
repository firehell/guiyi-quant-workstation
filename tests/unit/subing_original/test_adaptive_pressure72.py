from dataclasses import replace
from types import SimpleNamespace

from scripts.research import subing_adaptive_pressure72 as m
from tests.unit.subing_original.test_adaptive_timing61 import timed_row


def narrow_long(row, ticks):
    f = row.execution.facts
    bar = row.execution.bar
    return replace(row,execution=replace(row.execution,bar=replace(bar,high=bar.close+ticks*f.tick_size)))


def test_five_minute_forecast_omits_the_signal_end_and_requires_full_same_session():
    series = [narrow_long(timed_row(k),1 if k in (10,11,12) else 4) for k in range(10,16)]
    end = series[-1].execution.bar
    by_key = {(x.execution.bar.physical_contract,x.execution.bar.bar_end):x for x in series}
    signal = dict(at=end.bar_end.isoformat(),confirmed_at=(end.bar_end+m.exits.t.base.p9.TICK).isoformat(),
                  contract=end.physical_contract,side='LONG')
    evidence = m.history(signal,SimpleNamespace(rows=by_key))
    assert evidence['score']==3 and evidence['flagged']
    assert all(x['at']<end.bar_end for x in evidence['records'])
    # Changing the signal minute OHLC, which an earlier study used, is irrelevant here.
    revised = dict(by_key)
    revised[end.physical_contract,end.bar_end] = narrow_long(series[-1],1)
    assert m.history(signal,SimpleNamespace(rows=revised))==evidence
    absent = dict(by_key)
    del absent[end.physical_contract,end.bar_end-m.MINUTE]
    check = m.history(signal,SimpleNamespace(rows=absent))
    assert check['score'] is None and not check['flagged'] and len(check['unknown'])==1


def test_failed_quote_may_have_later_price_compatibility_but_it_is_not_an_actual_fill():
    first = narrow_long(timed_row(16,session_end=17),1)
    second = narrow_long(timed_row(17,session_end=17),4)
    bar = first.execution.bar
    at = bar.bar_end
    contract = bar.physical_contract
    market = SimpleNamespace(rows={(contract,at):first,(contract,at+m.MINUTE):second},
                             sessions={(contract,bar.trading_day,bar.session_open_at):at+m.MINUTE})
    request = m.quotes.Rejection(contract,'LONG',at-m.MINUTE,at-m.MINUTE/2,at,4,bar.close-10,'source')
    proof = m.next_quotes(market,request,at)
    assert proof['first']['blockers']==(m.OUTSIDE,)
    assert proof['earliest_market']['offset']==1 and proof['cutoff']=='SESSION_END'
    assert 'actual_later_fill' not in proof


def test_grade_preserves_gates_and_unknown_histories_separate_from_quote_false_positives():
    rows = [dict(result=r,forecast=dict(score=score,flagged=flag)) for r,score,flag in (
        ('QUOTE_REJECTED',3,True),('QUOTE_REJECTED',2,False),('SAME_CLOCK_BOTH_FILLED',3,True),
        ('SAME_CLOCK_BOTH_FILLED',1,False),('QUOTE_REJECTED',None,False),('HIGH_GATE_P7',3,True))]
    counts = m.grade(rows)['counts']
    assert counts==dict(TP=1,FN=1,FP=1,TN=1,HISTORY_UNKNOWN=1,HIGH_GATE_P7=1)
