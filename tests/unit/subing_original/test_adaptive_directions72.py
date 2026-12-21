from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_directions72 as study


TRACE = '0191156221fb4ceb0f408d27cf859dcfa22e2cfd7e1698f1b02831eb0d75c8ba'
PRESSURE = 'ebcbf77f24128ebb7f6f9509a3ba0dddde44f37cf8add34075afa799f7699683'


def local(folder,pin):
    if not (folder/(pin+'.json')).is_file():
        pytest.skip('Requires the locally opened JM archives')
    return study.read(folder,pin)


def test_only_the_opening_geometry_can_change():
    signal = dict(side='LONG',at=1,volume_ratio='1/1',aligned=True,range_reason='P18_UNPROVEN',
                  action='DO_NOT_OPEN',geometry='FAR')
    new = dict(signal,geometry='NEAR',action='WAIT_OPENING_RANGE')
    assert study.pick(signal,new,('SHORT',))==signal
    assert study.pick(signal,new,('LONG',))==new
    for field,value in [('side','SHORT'),('at',2),('range_reason','P17_RANGE_EXIT_CONFIRMED'),
                        ('aligned',False),('volume_ratio','2/1')]:
        with pytest.raises(ValueError,match='DIRECTIONS72_SOURCE'):
            study.pick(signal,dict(new,**{field:value}),('LONG',))


def test_direction_split_averages_two_orders_only_once():
    assert study.split(*map(D,(10,14,13,11)))==dict(change=1,long=1,short=0,interaction=-6)
    assert study.split(*map(D,(0,-1,4,6)))==dict(change=6,long=D('0.5'),short=D('5.5'),interaction=3)


def test_original_strict_cannot_be_used_as_a_direction_variant():
    assert study.chain.STRICT not in study.Replay.probes
    assert set(study.Replay.runs)==set(study.PINS)
    assert study.Replay.directory!=study.chain.OUTPUT
    assert study.Replay.protocol!=study.Diagnostic.protocol!=study.chain.PLAN
    with pytest.raises(ValueError,match='CHAIN71_GROUP'):
        study.Replay(None,study.chain.STRICT,1,None)


@pytest.fixture(scope='module')
def report():
    return local(study.OUTPUT,study.PRIMARY)


@pytest.mark.parametrize('t',[1,2])
def test_archived_accounts_are_exactly_their_directional_decisions(report,t):
    data = report['by_cost'][str(t)]
    design = local(study.OUTPUT/'design',study.DESIGN)
    controls = local(study.chain.OUTPUT/'accounts',study.chain.PINS[study.chain.PROBE,t])
    contrast = local(study.model.OUTPUT/'signals',design['inputs']['contrast'])
    for name,sides in study.SIDES.items():
        stats = data['accounts'][name]
        if name=='base':
            assert controls['proof']==design['inputs']['base']
            continue
        book = local(study.OUTPUT/'accounts',study.PINS[name,t])
        study.verify(name,t,design,book,controls)
        assert book['signal_decisions']==[
            (b if a['side'] in sides else a) for a,b in zip(controls['signal_decisions'],contrast['rows'],strict=True)]
        assert stats['account']==study.PINS[name,t] and D(stats['net'])==D(book['settled_net'])
        assert sum(D(x['net']) for x in stats['quarters'])==D(stats['net'])
        assert len(book['attempts'])=={'long':374,'short':381,'both':414}[name]
        with pytest.raises(ValueError,match='PARITY'):
            study.verify(name,t,design,dict(book,management_policy='other'),controls)


def test_directional_gain_includes_indirect_effects(report):
    for t in ('1','2'):
        data = report['by_cost'][t]
        pair = data['pairs']['base_long']
        assert D(pair['direct'])<0<D(pair['net']) and D(pair['quarters']['without_best_quarter'])<0
        assert D(pair['direct'])+D(pair['other'])==D(pair['net'])
        effects = data['effects']['net']
        assert D(effects['long'])+D(effects['short'])==D(data['pairs']['base_both']['net'])
        assert sum(D(q['interaction']) for q in data['effects']['quarters'])==D(effects['interaction'])


def test_pressure_rejections_are_not_later_fills(report):
    pressure = local(study.OUTPUT/'pressure',PRESSURE)
    assert pressure['source']==study.PRIMARY
    for key,n in [('base',59),('both',62)]:
        r = pressure['results'][key]
        assert len(r['rejections'])==n and not r['actual_delays']
        assert D(r['concentration']['net'])==-D(report['pressure'][key]['groups']['BASE_ONLY:OPEN_QUOTE']['net'])


def test_reverting_one_loss_can_remove_a_later_profitable_short(report):
    result = local(study.OUTPUT/'trace',TRACE)
    assert result['protocol']==study.TRACE and result['primary']==study.PRIMARY
    assert study.select(report['by_cost']['1']['pairs']['base_long']['rows'])==(result['target'],result['focus'])
    first,second = (result['costs'][k] for k in ('1','2'))
    assert first['before']['recoveries'][0]['allowed'] and not first['after']['recoveries']
    assert first['after']['attempts'][-1]['status']=='P7_PRODUCT_NET_LOSS_STREAK'
    assert D(first['changes']['net'])==D('2607.336')-D('14133.267')
    assert D(second['changes']['net'])==D('2847.324')-D('1707.12')
    for t in study.TICKS:
        previous = local(study.OUTPUT/'accounts',study.PINS['long',t])
        restored = local(study.OUTPUT/'accounts',study.DIAGNOSTICS[t])
        assert [x['at'] for x,y in zip(previous['signal_decisions'],restored['signal_decisions'],strict=True)
                if x!=y]==[result['target'][2]]
