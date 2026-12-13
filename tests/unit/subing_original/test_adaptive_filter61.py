from datetime import datetime, timezone, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_filter61 as f

NOW = datetime(2026,2,12,2,tzinfo=timezone.utc)
KEY = ('JM2605','LONG',NOW)


def test_only_fresh_open_is_held_and_prior_evidence_survives():
    row = dict(frequency='15m', at=NOW, side='LONG', reason='OK', action='OPEN_LONG', evidence='source')
    veto = {NOW:'a'*64}
    got = f.filtered({NOW:row},veto)[NOW]
    assert got['action']==f.WAIT and got['prior_reason']=='OK' and got['prior_action']=='OPEN_LONG'
    assert row['action']=='OPEN_LONG' and got['box_proof']==veto[NOW] and row['evidence']!=got['evidence']
    assert f.filtered({NOW:row},{})[NOW]==row
    for action in ('DO_NOT_OPEN','WAIT_OPENING_RANGE','WAIT_EVIDENCE'):
        source = {NOW:dict(row,action=action)}
        assert f.filtered(source,veto)==source
    with pytest.raises(ValueError,match='CLOCK'):
        f.filtered({NOW:row},{NOW+timedelta(minutes=15):'a'*64})
    with pytest.raises(ValueError,match='EVIDENCE'):
        f.filtered({NOW:row},{NOW:'missing'})
    with pytest.raises(ValueError,match='ACTION'):
        f.filtered({NOW:dict(row,side='SHORT')},veto)


def attempt(key,status):
    name,side,at = key
    return dict(contract=name,side=side,at=at.isoformat(),status=status)


def account(cash,net,*actions):
    return dict(daily=[dict(cash=str(1000000+cash))],settled_net=str(net),
                attempts=actions,order_events=[],ledger_commands=[])


def test_skipped_loss_is_not_the_whole_effect_of_new_entry():
    later = (*KEY[:2],NOW+timedelta(hours=2))
    old = account(-20,-20,attempt(KEY,'QUEUED'),attempt(later,'P7_PRODUCT_NET_LOSS_STREAK'))
    new = account(-3,-40,attempt(later,'QUEUED'))
    before = {KEY:SimpleNamespace(realized=D(-20),settled=D(-20),shape=('close',))}
    after = {later:SimpleNamespace(realized=D(-3),settled=D(-40),shape=('unclosed',))}
    got = f.pair(before,after,{KEY},old,new,None,1)
    assert (got['direct'],got['indirect'],got['cash_change'],got['delta'])==(20,-40,17,-20)
    assert got['p7']['removed']==[(later,'P7_PRODUCT_NET_LOSS_STREAK')]
    with pytest.raises(ValueError,match='BRIDGE'):
        f.pair(before,after,{KEY},old,dict(new,settled_net='-3'),None,1)
    with pytest.raises(ValueError,match='ATTEMPTS'):
        f.pair(before,after,set(),old,new,None,1)


def test_no_original_fill_no_attributable_profit():
    old = account(0,0,attempt(KEY,'SAME_CLOCK_CHANGE_OR_OCCUPIED'))
    got = f.pair({},{},{KEY},old,account(0,0),None,2)
    assert got['delta']==0 and got['kinds']=={'NO_ORIGINAL_FILL':1}


def test_only_complete_buckets_with_less_volume_may_wait():
    t = NOW-f.WIDTH
    prior = dict(volume='100',bar_end=t.isoformat(),confirmed_at=(t+timedelta(microseconds=1)).isoformat())
    current = dict(volume='99',bar_end=NOW.isoformat())
    widths = {t:f.WIDTH,NOW:f.WIDTH}
    assert f.volume_gate(current,prior,widths)=='DECREASE'
    for size in ('100','101'):
        assert f.volume_gate(dict(current,volume=size),prior,widths)=='NO_DECREASE'
    assert f.volume_gate(current,None,widths)=='UNPROVEN'
    assert f.volume_gate(current,prior,{t:f.ONE,NOW:f.WIDTH})=='UNPROVEN'
    with pytest.raises(ValueError,match='VOLUME_CLOCK'):
        f.volume_gate(current,dict(prior,confirmed_at=NOW.isoformat()),widths)


def test_pinned_accounts_can_be_recomputed_from_their_legs():
    from scripts.research import subing_adaptive_report61 as report

    matrix = report.comparison()
    assert [len(x) for x in matrix]==[5,5,3,3]
    for index, (wide,thin) in enumerate(zip(
            f.h.d.read(f.OUTPUT,f.MAIN)['results'], f.h.d.read(f.OUTPUT,report.NARROW)['results'],strict=True)):
        assert wide['cost']==thin['cost'] and wide['parent']==thin['parent']
        prior = f.h.d.read(f.h.OUTPUT/'accounts',wide['parent'])
        skipped = []
        for lane,item in enumerate((wide,thin),1):
            a = f.h.d.read(f.OUTPUT/'accounts',item['account'])
            blocked = {x['at'] for x in a['signal_decisions'] if x['action']==f.WAIT}
            skipped.append(blocked)
            assert all(x==y for x,y in zip(a['signal_decisions'],prior['signal_decisions'],strict=True)
                       if x['at'] not in blocked)
            assert sum(D(t['net']) for t in item['changes'])==D(item['delta'])==sum(map(D,item['shifts']))
            assert D(item['net'])==D(prior['settled_net'])+D(item['delta'])
            assert report.amount(item['net'])==matrix[index][lane]['net']
        assert skipped[1]<skipped[0] and list(map(len,skipped))==[27,10]
    assert matrix[1][-1]['impact']==['40,223.28','66,938.51']
    assert 'https://' not in report.build()


def test_paired_labels_only_explain_the_example_that_inspired_volume_gate():
    from scripts.research import subing_adaptive_report61 as view
    from scripts.research import subing_adaptive_volume61 as volume

    labels = volume.report()['rows']
    wide = f.h.d.read(f.OUTPUT,f.MAIN)['results'][0]
    narrow = f.h.d.read(f.OUTPUT,view.NARROW)['results'][0]
    def actions(folder,digest):
        rows = f.h.d.read(folder/'accounts',digest)['signal_decisions']
        return {(r['contract'],r['at'],r['side']):r['action'] for r in rows}
    old = actions(f.h.OUTPUT,wide['parent'])
    box = actions(f.OUTPUT,wide['account'])
    both = actions(f.OUTPUT,narrow['account'])
    differences = []
    score = {k:[0,0,0] for k in ('actual','equal')}
    counts = dict(actual=0,equal=0)
    for row in labels:
        product,name,freq,_,at,side = row['key']
        if (product,freq)!=('jm','15m'):
            continue
        key = name,at,side
        if old[key]!=box[key] or old[key]!=both[key]:
            differences.extend(row['cases'])
        for lane in score:
            if row[lane] is None:
                continue
            counts[lane] += 1
            # The same number of contracts in two complete JM15 buckets cannot be shrinking.
            candidate = both[key] if lane=='actual' else old[key]
            for index,action in enumerate([old[key],box[key],candidate]):
                category = volume.s.a.action_class('OBSERVE' if action==f.WAIT else action)
                score[lane][index] += category==volume.s.a.action_class(row[lane])
    assert differences==['A12b'] and counts==dict(actual=14,equal=12)
    assert score==dict(actual=[9,10,10],equal=[9,8,9])
