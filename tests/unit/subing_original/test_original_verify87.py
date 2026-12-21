from dataclasses import asdict, replace

import pytest

from scripts.research import subing_original_verify87 as audit


def old(ticks):
    m = audit.original
    return m.read(m.OUTPUT/'accounts',m.PINS[m.chain.PROBE,ticks])


@pytest.mark.parametrize('ticks',[1,2])
def test_old_books_reconcile_first_known_single_macd_veto(ticks):
    report = old(ticks)
    execution,factors,_ = audit._prepared()
    market = audit.s2.ob.replay.Market(execution,factors)
    paths,receipts = audit.receipt_paths(report)
    at = audit.AT('2023-02-03T03:00:00+00:00')
    context, = [p for p in paths.values() if p['path'].side=='SHORT' and at in p['marks']]
    state = audit.prestate(context,at,market)
    assert len(audit.payload_hash(audit.public_state(state))) == 64
    assert audit.public_state(None) is None
    assert audit.public_state(state)['next_bucket'] == asdict(state['next_bucket'])
    assert not any(k[-1]==at for k in receipts)
    upper = state['upper']
    mock = {'target':audit._wire(asdict(replace(upper,supports_holding=True))), 'approval':{
        'known_at':state['known'].isoformat(),'target_bar_end':upper.bar_end.isoformat(),
        'from_frequency':state['period'],'to_frequency':upper.frequency}}
    audit.verify_override(state,mock)
    with pytest.raises(ValueError,match='S2_ELIGIBLE_PREFIX'):
        audit.verify_override(state | {'gross':audit.ZERO},mock)
    with pytest.raises(ValueError,match='SOLE_MACD_VETO'):
        audit.verify_override(state | {'witness':state['witness'] | {'dif':state['witness']['dea']-1}},mock)


def test_divergent_order_before_handover_rejects_global_prefix():
    date = '2023-02-03T03:00:00.000001+00:00'
    same = dict(after=1,command=dict(kind='Basis',value={}))
    old = dict(run_id='old',ledger_commands=[same,dict(after=3,command={'kind':'Basis'})],fills=[],order_events=[],
               management=[],attempts=[],preflight=[])
    new = dict(run_id='new',ledger_commands=[same,dict(after=2,command=dict(kind='ManagementHandover',
        value={'approval':{'known_at':date}}))],fills=[],order_events=[],management=[],attempts=[],preflight=[])
    assert audit.earliest_command(old,new)['prefix_commands']==1
    old['order_events'] = [{'at':'2023-02-03T03:00:00+00:00'}]
    with pytest.raises(ValueError,match='PREFIX_ORDER_EVENTS'):
        audit.earliest_command(old,new)
