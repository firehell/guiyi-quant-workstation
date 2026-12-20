from decimal import Decimal as D
from fractions import Fraction
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_reentry81 as m


def local(folder,pin):
    if not (folder/(pin+'.json')).is_file():
        pytest.skip('requires fixed JM historical evidence')
    return m.read(folder,pin)


@pytest.mark.parametrize('q,p,result',[(99,100,'OBSERVE'),(100,100,'OPEN_LONG'),(101,100,'OPEN_LONG'),
                                       (None,100,'WAIT_EVIDENCE'),(10,0,'WAIT_EVIDENCE')])
def test_only_confirmed_reentry_changes_the_final_action(q,p,result):
    group = m.volume_group(None if q is None else D(q),D(p))
    row = dict(source='s',side='LONG',action='OPEN_LONG',before_range='OPEN_LONG',evidence='e')
    event = dict(group=group,source='s')
    assert m.project(row,None,'all') is row
    assert m.project(row,event,'shrink')['action']==result
    assert m.project(row,event,'all')['action']=='OBSERVE'
    assert m.project(row,event,'all')['before_range']=='OPEN_LONG'
    with pytest.raises(ValueError,match='GATE'):
        m.project(dict(row,action='WAIT_OPENING_RANGE'),event,'all')


def test_positive_count_matches_conditional_mean_with_unfilled_and_open_separated():
    keys = [('JM2305','LONG',i) for i in range(5)]+[('JM2305','SHORT',0)]
    events = {k:dict(group='shrink' if i in (0,1,3) else 'retained') for i,k in enumerate(keys)}
    rounds = {k:SimpleNamespace(path=SimpleNamespace(closed=i!=4),realized=D(p))
              for i,(k,p) in enumerate(zip(keys,[4,-1,0,2,5,5],strict=True)) if i!=3}
    observed = m.stratified(events,rounds)
    assert observed['compared']==3 and observed['observed']==1
    assert Fraction(observed['expected'])==Fraction(2,3) and observed['gap']=='1/3'
    assert observed['excluded']==dict(not_filled=1,open=1,no_overlap=1)


def test_signal_scope_is_nested_with_no_new_entries_or_changes_to_upstream_decisions():
    m.protocol()
    design = local(m.OUTPUT/'design',m.DESIGN)
    facts = local(m.opening.OUTPUT,m.MARKET)
    base = local(m.chain.OUTPUT/'signals',m.BASE)
    assert design['counts']==dict(shrink=49,retained=83)
    for arm,n in [('all',132),('shrink',49)]:
        rows,scale,_ = m.bundle(arm)
        assert scale==base['scale']
        different = 0
        for raw,bar,row in zip(base['rows'],facts['rows'],rows.values(),strict=True):
            current = m.wire(row)
            should_wait = (raw['action'].startswith('OPEN_') and bar['state']['phase']=='INSIDE_AFTER_RETURN'
                           and (arm=='all' or Fraction(raw['volume_ratio'])<1))
            if not should_wait:
                assert raw==current
                continue
            different+=1
            assert current['action']=='OBSERVE'
            assert {k for k,v in current.items() if v!=raw[k]}=={'action','reason','evidence'}
        assert different==n


@pytest.mark.parametrize('ticks',[1,2])
def test_replay_partitions_match_original_cash_floating_and_net(ticks):
    report = local(m.OUTPUT,m.SUMMARY)['results'][str(ticks)]
    for arm,stats in report['stats'].items():
        book = m.load(arm,ticks)
        assert stats['net']==book['settled_net'] and stats['days']==783
        assert D(stats['realized'])+D(stats['floating'])==D(stats['net'])
    changes = report['changes']
    for name,n in [('all',132),('shrink',49),('extra',83)]:
        delta = changes[name]
        assert len([r for r in delta['rows'] if r['kind']=='REMOVED'])==n
        assert sum(D(x['net']) for x in delta['impact'].values())==D(delta['net'])
        assert D(delta['direct'])+D(delta['other'])==D(delta['net'])==sum(map(D,delta['quarters']['deltas']))
    assert D(changes['shrink']['net'])+D(changes['extra']['net'])==D(changes['all']['net'])
    assert D(changes['shrink']['direct'])>0 and D(changes['shrink']['quarters']['late'])<0
    assert (D(changes['shrink']['net'])>0)==(ticks==1)


def test_all_341_opportunities_match_the_independent_command_recovery():
    from scripts.research import subing_adaptive_verify81 as verify
    cash = local(m.OUTPUT,m.SUMMARY)['results']
    audit = local(verify.OUTPUT,'97d2ddf92d0b41354f0e7ffce63f2dce8ceebef16aa9afdedf7af724240e7b07')
    for (arm,ticks),pin in m.PINS.items():
        expected = audit['cases'][arm+str(ticks)]
        result = cash[str(ticks)]['changes'][arm]
        assert expected['account']==pin and expected['parent']==m.chain.PINS[m.chain.PROBE,ticks]
        assert D(expected['groups']['REMOVED_FILLED']['net'])==D(result['direct'])
        assert len(result['rows'])==len(expected['rows'])==341
        for row,witness in zip(result['rows'],expected['rows'],strict=True):
            assert row['key']==witness['anchor']
            for k in ('net','cash','settlement_mark'):
                assert D(row[k])==D(witness[k])
