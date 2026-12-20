from copy import deepcopy
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_priority78 as study

exits = study.m.previous.exits
AT = study.AT


def test_only_technical_then_audited_time_clear_on_same_completed_clock():
    at = '2024-12-03T03:30:00+00:00'
    stamp = '2024-12-03T03:30:00.000001+00:00'
    candle = dict(contract='JM2501',frequency='60m',at=at)
    hold = dict(candle,status='HOLD',quantity=3,reasons=[])
    reason = [exits.duration.SIXTY_REASON]
    clear = dict(candle,status='TIME_CLEAR',reasons=reason)
    mark = dict(confirmed_at=stamp,position_id='active',frequency='60m',contract='JM2501')
    order = dict(mark,action='CLEAR',quantity=3,reasons=reason)
    ledger = SimpleNamespace(closes={('JM2501',AT(at)):mark},exits={'execution':order})
    index = exits.manager_stamps([hold,clear],ledger)
    path = SimpleNamespace(path=SimpleNamespace(contract='JM2501',entered=AT(at),position='active',closed=False))
    timeline = exits.management(dict(manager=index,ledger=ledger),path)
    assert list(timeline)==[stamp]
    assert [r['state'] for r in timeline[stamp]]==[hold,clear]
    for records in ([hold,hold],[clear,hold],[hold,clear,clear],[hold,dict(clear,frequency='15m')],
                    [hold,dict(clear,reasons=['OTHER'])]):
        with pytest.raises(ValueError,match='MANAGER_STAMP'):
            exits.manager_stamps(records,ledger)
    for wrong in ({'quantity':2},{'position_id':'stale'},{'confirmed_at':at},{'action':'REDUCE'}):
        ledger.exits = {'execution':order|wrong}
        with pytest.raises(ValueError,match='DURATION_ORDER'):
            exits.manager_stamps([hold,clear],ledger)


def local(directory,pin):
    if not (directory/(pin+'.json')).is_file():
        pytest.skip('local JM evidence required')
    return study.read(directory,pin)


def test_bind_only_same_direction_confirmed_candidate_without_dropping_30m():
    m = study.m
    market = local(m.OUTPUT/'market',m.MARKET)
    chosen = study.eligible()
    original = m.bundle()[0]
    rows,_,proof = study.bundle()
    assert proof==study.SIGNAL and len(rows)==1379 and len(chosen)==2
    assert sum(r.get('entry_frequency')=='30m' for r in rows.values())==6
    assert [at for at,row in rows.items() if row!=original[at]]==list(chosen)
    for at,event in chosen.items():
        row = original[at]
        pair = next((r for r in market['opportunities'] if AT(r['at'])==at),None)
        assert rows[at]==dict(row,entry_frequency='60m',entry_evidence=study.digest(event))
        for changed in (dict(upper='LONG'),dict(source='unrelated'),dict(known=event['at']),
                        dict(others=[['1d','SHORT','extra']]),dict(both_short=False)):
            with pytest.raises(ValueError,match='PRIORITY78'):
                study.choose(row,event|changed,pair)
        for field,value in (('known',event['at']),('close_minus_average','0')):
            late = deepcopy(event)
            late['evidence']['prior'][field]=value
            with pytest.raises(ValueError,match='QUALIFICATION'):
                study.choose(row,late,pair)


@pytest.mark.parametrize('ticks,statuses,delta',[
    (1,['FILLED','SAME_CLOCK_CHANGE_OR_OCCUPIED'],'-524.856'),
    (2,['SLIPPAGE_OUTSIDE_BAR','FILLED'],'1289.451')])
def test_paired_receipts_preserve_all_attempts_and_separate_the_duration_exit(ticks,statuses,delta):
    paired = local(study.OUTPUT/'paired',study.PAIRED[ticks])
    diff = paired['changes']
    assert paired['account']==study.ACCOUNTS[ticks] and paired['baseline']==study.m.ACCOUNTS[ticks]
    assert len(diff['all_attempts'])==341 and len(diff['targets'])==2
    assert D(diff['target_net'])==D(diff['net'])==D(delta) and D(diff['other_net'])==0
    assert [r['after']['status'] for r in diff['targets']]==statuses
    filled, = [r['after'] for r in diff['targets'] if r['after']['status']=='FILLED']
    assert filled['plan'][0]['frequency']=='60m'
    assert sum(leg['quantity'] for leg in filled['legs'][1:])==filled['legs'][0]['quantity']==4
    if ticks==2:
        assert len(filled['management'])==6
        assert [step['key'][0] for step in filled['management'][-1][1]]==['HOLD','TIME_CLEAR']
        assert [leg['quantity'] for leg in filled['legs']]==[4,1,3]
        assert AT(filled['legs'][-1]['fill_at'])>AT(filled['management'][-1][0])


def test_p14_uses_remaining_lots_and_signed_gross_not_whole_trade_net():
    from scripts.research import subing_adaptive_mark78 as tail

    assert tail.mark('SHORT',D('1270'),D('1270'),4,D('60'))==0
    assert tail.mark('SHORT',D('1269.5'),D('1270'),4,D('60'))==-120
    assert tail.mark('LONG',D('1144.5'),D('1144'),3,D('60'))==-90
    with pytest.raises(ValueError,match='POSITION'):
        tail.mark('LONG',D('1144.5'),D('1144'),0,D('60'))
    data = local(tail.OUTPUT,tail.PIN)
    assert data['source']==tail.SOURCE
    rows = [r for edge in data['groups'] for r in edge['checks']]
    assert len(rows)==10 and len({tuple(r['key']) for r in rows})==3
    for row in rows:
        assert D(row['low']['gross'])==0 and not row['low']['orders']
        order, = row['high']['orders']
        assert order['quantity']==row['high']['remaining'] and order['action']=='CLEAR'
        assert order['reasons']==[tail.law.TAIL_REASON] and D(row['high']['gross'])<0
