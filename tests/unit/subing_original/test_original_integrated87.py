from decimal import Decimal as D

import pytest

from scripts.research import subing_original_integrated87 as study


def test_scopes_are_disjoint():
    study.protocol()
    assert study.Clocked.runs==((study.CLOCKED,1),)
    assert study.Clocked.probes=={study.CLOCKED:study.distance.VERSION}
    assert set(study.Clocked.runs).isdisjoint(study.base.RUNS)
    assert len(set(study.PINS.values()))==3
    assert set(study.PINS.values()).isdisjoint(study.base.PINS.values())
    with pytest.raises(ValueError, match='PREACTIVATION_ORDER'):
        study.Clocked.attempt(None,None,None,None)


def test_future_label_fails_even_when_no_actions_changed():
    r = dict(at=1,confirmed_at=2,action='DO_NOT_OPEN',geometry='UNPROVEN')
    rows = [r]*726+[dict(r,action='WAIT_EVIDENCE')]*653
    study.preactivation(rows)
    for bad in (dict(r,geometry='NEAR'),dict(r,confirmed_at=1)):
        with pytest.raises(ValueError,match='FUTURE_LABEL'):
            study.preactivation([bad]+rows[1:])
    with pytest.raises(ValueError,match='PREACTIVATION'):
        study.preactivation(rows[:-1])


def book(*values):
    days = ('2024-12-30','2024-12-31','2025-01-02')
    return dict(daily=[dict(day=d,equity=str(x)) for d,x in zip(days,values,strict=True)],
                settled_net=values[-1]-100)


def test_contribution_uses_change_in_difference_and_keeps_losing_days():
    a,b = book(99,102,80),book(100,107,82)
    assert study.contribution(a,b)==dict(delta=2,annual={'2024':5,'2025':-3},changed=3,
                                        best_day='2024-12-31',best=4,excluding_best=-2)
    with pytest.raises(ValueError,match='BRIDGE'):
        study.contribution(a,dict(b,settled_net=1))
    b['daily'][1]['day']='2024-12-29'
    with pytest.raises(ValueError,match='DAY'):
        study.contribution(a,b)


def test_partial_exit_is_not_a_closed_round():
    r = dict(daily=[dict(cash='1000040.25',equity='1000030.25')],gross=44,fees='3.75',
             settled_net='30.25',closed=[dict(net=12)],minute_drawdown=80,ending_lots=3,
             fills=[dict(action=k) for k in ('OPEN','CLEAR','OPEN','REDUCE')])
    totals = study.money(r)
    assert totals['unfinished_booked']==D('28.25') and totals['floating']==-10
    assert totals['closed']==12 and totals['opened']==2 and totals['rounds']==1
    with pytest.raises(ValueError,match='SETTLEMENT'):
        study.money(dict(r,fees=4))


def test_concentration_preserves_sign_and_checks_bridge():
    values = [-5,-1,2,7]
    trace = dict(rows=[dict(group='A',net=x) for x in values]+[dict(group='B',net=10)],
                 groups={'A':{'net':3}})
    assert study.sensitivity(trace,'A')==dict(count=4,positive=2,median=D('0.5'),
                                              excluding_best=-4,worst_five=3)
    trace['rows'][0]['net'] = 0
    with pytest.raises(ValueError,match='GROUP'):
        study.sensitivity(trace,'A')


def test_rejected_path_uses_exact_signal_and_one_tick_sign():
    r = dict(group='BASE_ONLY:OPEN_QUOTE',anchor=['JM2501','LONG','t'],net='-31.25',
             after_open=dict(status='SLIPPAGE_OUTSIDE_BAR'))
    trace = dict(rows=[r])
    p = dict(anchor=r['anchor'],category='closed_wait',settled='31.25',first_wait={'at':'later'})
    assert study.rejected_paths(trace,[p])=={True:(1,D('31.25')),False:(0,0)}
    with pytest.raises(ValueError,match='REJECTION_PATH'):
        study.rejected_paths(trace,[dict(p,settled=r['net'])])
    with pytest.raises(ValueError,match='DUPLICATE_PATH'):
        study.rejected_paths(trace,[p,p])
