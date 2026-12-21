from decimal import Decimal as D

import pytest

from scripts.research import subing_adaptive_trend76 as t


def local(folder,pin):
    if not (folder/(pin+'.json')).is_file():
        pytest.skip('Requires the sealed JM offline research archives')
    return t.read(folder,pin)


def test_filter_changes_only_an_existing_admission_in_the_selected_direction():
    row = dict(side='LONG',at='2024-01-02T02:00:00+00:00',action='OPEN_LONG',before_range='OPEN_LONG',
               higher=[('30m','2024-01-02T01:30:00+00:00','1','10'),
                       ('60m','2024-01-02T01:00:00+00:00','-2','-20')])
    expected = dict(row,action='OBSERVE',before_range='OBSERVE',reason=t.model.REASON)
    assert t.filtered(row,('LONG',))==expected
    assert t.filtered(row,('SHORT',)) is row
    for action in ('WAIT_EVIDENCE','WAIT_OPENING_RANGE','DO_NOT_OPEN'):
        veto = dict(row,action=action)
        assert t.filtered(veto,('LONG',)) is veto
    assert t.filtered(dict(row,higher=row['higher'][:1]),('LONG',))['action']=='OBSERVE'
    for invalid in (row['higher']*2,[('30m',row['at'],'1','10')]):
        with pytest.raises(ValueError,match='CLOCK'):
            t.filtered(dict(row,higher=invalid),('LONG',))


def test_dependency_does_not_subtract_a_loss_as_a_win():
    rows = [dict(net=D(-8),key='first',kind='REMOVED'),dict(net=D(5),key='later',kind='LOST')]
    result = t.concentration(dict(rows=rows,direct=-8,other=5))
    assert result['direct']==dict(net=-8,best=None,without_best=-8)
    assert result['all']==dict(net=-3,best='later',without_best=-8)
    with pytest.raises(ValueError,match='UNEXPECTED_ADMISSION'):
        t.concentration(dict(rows=[dict(rows[0],kind='ADDED')]))


def test_sealed_design_matches_the_daily_prefix_and_other_fields():
    t.protocol()
    design = local(t.OUTPUT/'design',t.DESIGN)
    baseline = local(t.chain.OUTPUT/'signals',design['base'])
    original = local(t.chain.original.OUTPUT,t.chain.original.SEALED)
    assert len(baseline['rows'])==len(original['rows'])==1379
    assert t.chain.STRICT not in t.POLICIES
    for name,n in [('long',88),('short',24),('both',112)]:
        frozen = local(t.OUTPUT/'signals',design['signals'][name])
        assert baseline['scale']==frozen['scale']
        assert frozen['rows']==[t.filtered(r,t.pairs.SIDES[name]) for r in baseline['rows']]
        assert sum(x['action']=='OBSERVE' for x in frozen['rows'])==n
        for source,candidate in zip(original['rows'],frozen['rows'],strict=True):
            if candidate['action'].startswith('OPEN_'):
                assert source['action']=='WAIT_EVIDENCE' and source['gap']=='D3'


@pytest.mark.parametrize('ticks',[1,2])
def test_positions_and_counterfactual_attribution_stay_separate(ticks):
    doc = local(t.OUTPUT/'paired',t.PAIRED[ticks])
    ref = local(t.chain.OUTPUT/'accounts',t.chain.PINS[t.chain.PROBE,ticks])
    for name in t.POLICIES:
        local(t.OUTPUT/'accounts',t.PINS[name,ticks])
        pin,book = t.load(name,ticks,ref)
        s = doc['accounts'][name]
        assert s['account']==pin and s['net']==book['settled_net']
        assert sum(D(q['net']) for q in s['quarters'])==D(s['net'])
        pair = doc['pairs']['base_'+name]
        assert D(pair['net'])==D(s['net'])-D(ref['settled_net'])==D(pair['direct'])+D(pair['other'])
        assert pair['concentration']['all']['net']==pair['net']
    parts = doc['effects']['net']
    assert D(parts['long'])+D(parts['short'])==D(parts['change'])
    assert D(parts['long'])>0>D(parts['short'])


def test_equal_request_count_does_not_imply_matched_fills():
    doc = local(t.OUTPUT/'equal_count',t.EQUAL_COUNT)
    report = local(t.OUTPUT,t.SUMMARY)
    assert report['overlap']==t.wire(t.support_overlap())
    assert report['quarters']['base_long']=={'both_up':11,'both_down':1,'tie':1}
    for ticks,r in doc['reports'].items():
        pair = r['difference']
        assert pair['groups']['ADDED']['count']==pair['groups']['REMOVED']['count']==61
        assert D(r['gross'])-D(r['fees'])==D(pair['net'])
        assert r['old']==t.prior.PINS['intersection',int(ticks)] and r['new']==t.PINS['long',int(ticks)]
        assert pair['filled_changes']['ADDED']!=pair['filled_changes']['REMOVED']


def test_owner_chart_disagreements_do_not_imply_four_account_fills():
    answer = local(t.model.OUTPUT,'d96c6c447f73090d16e3788025e25cdc0fdf4b6613d2f502de95ef5dbae49e9d')
    assert answer['market']==local(t.OUTPUT/'design',t.DESIGN)['market']
    changed = [x for x in answer['answered'] if x['comparable'] and x['action']!=x['original']]
    assert sorted(x['names'][0] for x in changed)==['A12b','A31','J3','MAR02']
    for tick in (1,2):
        report = local(t.OUTPUT/'paired',t.PAIRED[tick])
        removed = {tuple(r['key']):r for r in report['pairs']['base_both']['rows'] if r['kind']=='REMOVED'}
        for x in changed:
            _,contract,freq,_,at,side = x['key']
            r = removed[contract,side,at]
            assert freq=='15m' and x['action']=='OBSERVE'
            if x['names']==['MAR02']:
                assert r['before']=='SAME_CLOCK_CHANGE_OR_OCCUPIED' and D(r['net'])==0
            else:
                assert r['before']=='FILLED' and D(r['net'])>0
