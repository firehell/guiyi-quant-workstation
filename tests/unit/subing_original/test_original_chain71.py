from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_chain71 as chain


SUMMARY = 'b87f72b3b797c236779ee6c64c921ec76904093043c56ee3e10d1457fcbe4229'


def test_strict_cannot_send_an_order_even_on_injected_action():
    with pytest.raises(ValueError,match='STRICT_ORDER'):
        chain.Chain.attempt(SimpleNamespace(arm=chain.STRICT),None,{},False)


def test_geometry_only_replaces_an_isolated_gap():
    common = dict(contract='JM2405',side='LONG',at=1,confirmed_at=2,source='s',higher=[],
                  range_reason='P17_RANGE_EXIT_CONFIRMED',range_exit=0)
    actual = dict(common,day='2024-01-11',action='WAIT_EVIDENCE',gap='D3')
    entry = dict(common,geometry='NEAR',action='OPEN_LONG',aligned=True)
    chain.bind_gate(actual,entry,actual['day'])
    for patch in (dict(gap='D3_AND_OPENING'),dict(action='DO_NOT_OPEN'),dict(higher=[1])):
        with pytest.raises(ValueError,match='ADMISSION|VETO|ENTRY_FACTS'):
            chain.bind_gate(dict(actual,**patch),entry,actual['day'])
    for patch in (dict(action='OPEN_SHORT'),dict(aligned=False),dict(geometry='FAR')):
        with pytest.raises(ValueError,match='ADMISSION'):
            chain.bind_gate(actual,dict(entry,**patch),actual['day'])


def test_no_mixing_when_openings_differ():
    with pytest.raises(ValueError,match='SAME_OPEN'):
        chain.envelope(dict(opening_changes=[{}]))


def local(folder,pin):
    if not (folder/(pin+'.json')).exists():
        pytest.skip('Needs the local JM71 research archives')
    return chain.read(folder,pin)


def test_strict_rejects_borrowed_positions_or_even_round_trip_legs():
    r = local(chain.OUTPUT/'accounts',chain.PINS[chain.STRICT,1])
    assert chain.verify(chain.STRICT,1,r)['actions']==dict(WAIT_EVIDENCE=653,DO_NOT_OPEN=726)
    for field in ('positions','fills','management','attempts','pending','ledger_commands'):
        with pytest.raises(ValueError,match='ORIGINAL_FLAT'):
            chain.verify(chain.STRICT,1,dict(r,**{field:[{}]}))


@pytest.mark.parametrize('ticks,total,handovers,resolved,no_wait,reduced',[
    (1,238,85,40,170,79),(2,196,65,35,147,73)])
def test_transfers_only_count_with_ledger_and_prior_upper(ticks,total,handovers,resolved,no_wait,reduced):
    data = local(chain.OUTPUT,SUMMARY)
    stats = data['stats']['new'+str(ticks)]
    report = local(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,ticks])
    assert chain.verify(chain.PROBE,ticks,report)['account']==stats['account']
    assert len(stats['paths'])==stats['filled']==total
    assert stats['resolved_by_transfer']==resolved
    assert sum(x['waits'] for x in stats['paths'])==stats['waiting']-resolved
    assert (stats['classes']['closed_no_wait'],stats['classes']['closed_no_wait_reduced'])==(no_wait,reduced)
    assert chain.transfers(report)==stats['handovers']==handovers
    cmd = next(x['command']['value'] for x in report['ledger_commands'] if x['command']['kind']=='ManagementHandover')
    cmd['target']['confirmed_at'] = cmd['approval']['known_at']
    with pytest.raises(ValueError,match='HANDOVER_PROOF'):
        chain.transfers(report)


def test_same_opening_bound_and_pressure_bridge():
    data = local(chain.OUTPUT,SUMMARY)
    for t,n in (('1',11),('2',8)):
        result = data['bridges'][f'old{t}_new{t}']
        bound = chain.envelope(result)
        assert chain.wire(bound)==data['bounds'][t]
        assert bound['better']+bound['worse']==n
        assert len(result['rows'])==341 and not result['opening_changes']
    assert D(data['stats']['old2']['net'])+D(data['bounds']['2']['upper_delta'])==D('-134024.3214')
    impact = data['bridges']['new1_new2']
    assert D(impact['net'])==D(impact['cash'])+D(impact['settlement_mark'])==D('-144093.4896')
    assert sum(D(x['net']) for x in impact['rows'])==D(impact['net'])


def test_first_wait_is_scoped_to_policy_and_prior_schedule():
    pin = '7600b342f8d36446fb578a9514068443f4b598f87c5edd2bd94a38b280f007e9'
    result = local(chain.OUTPUT/'checks',pin)
    assert result['source']==SUMMARY
    assert result['results']['new1']['counts']==dict(SHORT_NONPOSITIVE_FLOATING=9,
        SHORT_UPPER_UNSUPPORTIVE=8,SHORT_NO_HIGHER_IN_POLICY=3,LONG_NONPOSITIVE_FLOATING=3,
        SHORT_FIRST_COMPLETE_UPPER_UNPROVEN=2)
    for group in result['results'].values():
        for row in group['cases']:
            if row['gate']=='NO_HIGHER_IN_POLICY':
                assert row['frequency']=='60m' and row['higher'] is None
            if row['gate']=='FIRST_COMPLETE_UPPER_UNPROVEN':
                assert D(row['floating'])>0 and row['higher']['supports']
                assert row['higher']['confirmed_at']<row['at']
