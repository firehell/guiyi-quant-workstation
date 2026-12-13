from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_manager77 as m
from scripts.research import subing_adaptive_higher77 as higher


def local(name,pin):
    if not (m.OUTPUT/name/(pin+'.json')).is_file():
        pytest.skip('local JM evidence required')
    return m.read(m.OUTPUT/name,pin)


def test_selection_requires_one_synchronous_uncontested_pair_without_account():
    lower = dict(contract='JM2501',at='t',confirmed_at='k',source='native',frequency='15m',
                 action='OPEN_SHORT',side='SHORT')
    upper = dict(side='SHORT',independent_technical_qualification=True,rank_technical=True,
                 p17_reached=True,rank59={'verdict':'NEAR'},current_source='30',source='30')
    event = {'15m':lower,'30m':upper,'category':m.overlap.category(lower,upper,[]),
             'other_crosses':[],'contract':'JM2501','at':'t','confirmed_at':'k'}
    assert m.selected(lower,None) is lower
    assert m.selected(lower,event)==dict(lower,entry_frequency='30m',entry_evidence=m.digest(upper))
    for bad in (dict(accounts=[]),dict(other_crosses=['60m']),dict(contract='JM2409'),
                dict(confirmed_at='late'),dict(at='different'),{'30m':dict(upper,source='wrong')},
                {'30m':dict(upper,p17_reached=False)},{'30m':dict(upper,rank59={'verdict':'FAR'})}):
        with pytest.raises(ValueError,match='MANAGER77_A26'):
            m.selected(lower,event|bad)


def test_market_evidence_excludes_triple_from_six():
    m.protocol()
    events = local('market',m.MARKET)['opportunities']
    assert len(events)==44 and not any('accounts' in r for r in events)
    chosen = m.overlap.qualified_pairs(dict(rows=events))
    assert len(chosen)==6
    rows,_,_ = m.bundle()
    assert len(rows)==1379
    assert {k for k,r in rows.items() if 'entry_frequency' in r}=={k[1] for k in chosen}
    three, = [r for r in events if r['category']=='HIGHER_SAME_CLOCK_UNRESOLVED']
    assert 'entry_frequency' not in rows[m.AT(three['at'])]


@pytest.mark.parametrize('t,filled,issued,delta,spill,n',[
    (1,5,5,'1884.12','1207.86',1),(2,2,6,'-1356.60','-2302.905',3)])
def test_bridge_includes_all_changed_rounds_and_separates_mark(t,filled,issued,delta,spill,n):
    data = local('paired',m.PAIRED[t])
    assert data['account']==m.ACCOUNTS[t] and data['baseline']==m.chain.PINS[m.chain.PROBE,t]
    changes = data['changes']
    rows = changes['targets']
    assert len(changes['all_attempts'])==341 and len(rows)==6 and len(changes['indirect'])==n
    assert D(changes['other_net'])==D(spill)
    assert D(changes['target_net'])+D(spill)==D(delta)==D(changes['net'])==D(changes['cash'])
    assert D(changes['floating'])==0
    assert sum(D(r['net']) for r in rows+changes['indirect'])==D(delta)
    assert sum(r['after']['status']=='FILLED' for r in rows)==filled
    assert sum(r['after']['plan'] is not None for r in rows)==issued
    for r in rows:
        before,after = [r[k]['attempt'] for k in ('before','after')]
        assert D(after['stop'])>D(before['stop'])
        if r['after']['plan']:
            basis,estimate = r['after']['plan']
            assert basis['frequency']=='30m' and D(basis['ema'])+15==D(after['stop'])
            assert estimate['target_lots']==4 and D(estimate['target_loss'])==4*D(estimate['loss_per_lot'])


def test_upper_pairs_use_prior_daily_and_own_scale():
    d = local('higher',higher.PIN)
    assert (d['lower'],d['upper'],len(d['rows']))==(1379,395,15)
    matches = [r for r in d['rows'] if r['both_short']]
    assert [(r['contract'],len(r['others'])) for r in matches]==[('JM2309',0),('JM2501',1)]
    for r in matches:
        fact = r['evidence']
        assert m.AT(fact['prior']['known']) < m.AT(r['at'])
        assert fact['scale']['frequency']=='60m' and fact['scale']['verdict']=='NEAR'
        assert fact['choices']['actual']['original']['action']=='WAIT_EVIDENCE'
