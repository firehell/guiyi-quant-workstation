from datetime import datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_combined68 as s


AT = datetime.fromisoformat('2025-12-17T03:00:00+00:00')


def row(at,action):
    return dict(at=at,action=action,side='LONG',reason='NEAR',evidence='original',
                range_reason='P17_RANGE_EXIT_CONFIRMED')


def test_stall_only_delays_a_new_opportunity_and_never_reactivates_other_gates():
    second = AT+timedelta(minutes=15)
    for previous in ('DO_NOT_OPEN','WAIT_EVIDENCE','WAIT_R5_V2_BOX','WAIT_OPENING_RANGE','REDUCE','CLEAR'):
        rows = {AT:row(AT,'OPEN_LONG'),second:row(second,previous)}
        new = s.apply_stall(rows,{AT,second},s.BOX)
        assert new[second]==rows[second]
        assert rows[AT]['action']=='OPEN_LONG' and new[AT]['action']==s.WAIT
        assert new[AT]['prior_action']=='OPEN_LONG' and new[AT]['evidence']!=rows[AT]['evidence']
        assert s.apply_stall(new,{AT},s.BOX)==new
        assert s.apply_stall(rows,set(),s.BOX)==rows


def test_stall_rejects_missing_time_wrong_side_and_open_without_range_permission():
    market = row(AT,'OPEN_LONG')
    with pytest.raises(ValueError,match='STALL_CLOCK'):
        s.apply_stall({}, {AT},s.BOX)
    for change in (dict(at=AT+timedelta(minutes=1)),dict(side='SHORT'),dict(range_reason='P18_UNPROVEN')):
        with pytest.raises(ValueError,match='IDENTITY|OPEN_GATE'):
            s.apply_stall({AT:dict(market,**change)},{AT},s.BOX)


def test_effects_conserve_interaction():
    assert s.effects(*map(D,['1','4','-5','9']))==dict(level=3,stall=-6,interaction=11,change=8)


def test_same_request_count_can_hide_lost_and_added_trades(monkeypatch):
    a,b,c = [('JM2605','LONG',AT+timedelta(minutes=i*15)) for i in range(3)]
    def report(keys,net):
        return dict(requests={k:dict(status='QUEUED') for k in keys},settled_net=net,daily=[dict(cash=1000000+net)])
    def trade(net,shape):
        return SimpleNamespace(legs=[dict(gross=net,fee=0)],realized=D(net),floating=D(0),
                               close_floating=D(0),settled=D(net),shape=shape)
    monkeypatch.setattr(s.grid,'snapshot',lambda x:(x['requests'],{}))
    before = report([a,b],5),{a:trade(2,'a'),b:trade(3,'b')}
    after = report([b,c],10),{b:trade(4,'b2'),c:trade(6,'c')}
    result = s.attribute(before,after,None,1)
    assert result['net']==5 and result['direct']==4 and result['other']==1
    assert [x['kind'] for x in result['rows']]==['REMOVED','CHANGED','ADDED']
    with pytest.raises(ValueError,match='CASH'):
        s.attribute(before,(report([b,c],11),after[1]),None,1)


def test_combined_market_seal_has_exact_stall_and_level_identity():
    proof = '22a77c2c2792ea472052565b99e8cdffa68b96c919cb82328e939f35f35ae35f'
    if not (s.OUTPUT/(proof+'.json')).is_file():
        pytest.skip('Requires sealed local 68 account inputs')
    seal = s.pair.read(s.OUTPUT,proof)
    assert (seal['level'],seal['stall'],seal['protocol'])==(s.MARKET,s.BOX,s.PLAN)
    blocked = s.stall.blocked()
    source = s.pair.read(s.level.OUTPUT,s.MARKET)['rows']
    for a,b in [('base','stall'),('level','both')]:
        left,right = seal['rows'][a],seal['rows'][b]
        assert len(left)==len(source)==1379 and seal['scales'][a]==seal['scales'][b]
        for raw,updated,level in zip(left,right,source,strict=True):
            assert raw['source']==updated['source']==level['technical']['source']
            if a=='level':
                assert raw['geometry']==level['scale']['verdict']
            if raw['action'].startswith('OPEN_') and s.j.AT(raw['at']) in blocked:
                assert updated['action']==s.WAIT
            else:
                assert raw==updated


@pytest.mark.parametrize('key,value',[('entry_ticks',1),('exit_ticks',2),('parent','foreign'),
                                      ('scenario','first2'),('proof','other'),('scale','different')])
def test_delay_cannot_reuse_other_clock_or_other_account(key,value):
    candidate = dict(protocol=s.EXTRA,source=s.FIRST,timing=s.DELAY,scenario='delayed2',proof='abc',
                     parent='123',entry_ticks=2,exit_ticks=1,fee_factor='1',scale='frozen',arm='stall68_timing')
    s.verify_extra(candidate,'delayed2','123','abc','frozen')
    with pytest.raises(ValueError,match='CLOCK_ARM'):
        s.verify_extra(dict(candidate,**{key:value}),'delayed2','123','abc','frozen')


def test_earlier_rounds_matched_on_every_leg_and_time_not_only_on_open():
    from scripts.research import subing_original_support67 as support
    if not (s.OUTPUT/(s.FIRST+'.json')).is_file() or not (support.old.OUTPUT/(support.BRIDGE+'.json')).is_file():
        pytest.skip('Local first replay and earlier version witnesses required')
    old = s.pair.read(support.old.OUTPUT,support.BRIDGE)['results']['training']['rows']
    before = {row['at']:row['legs'] for row in old if row['legs'] and row['restriction']=='GEOMETRY_ONLY'}
    current = s.pair.read(s.OUTPUT,s.FIRST)['results']['1']['earlier']['rows']
    assert {row['at'] for row in current}==before.keys() and len(before)==7
    normalize = support.old.normalized
    for arm,count in zip(s.ARMS,(3,4,3,4),strict=True):
        matches = []
        for row in current:
            a,b = before[row['at']],row['variants'][arm]['legs']
            if b:
                assert normalize(a,economics_only=True)==normalize(b,economics_only=True)
                assert normalize(a)!=normalize(b)
                matches.append(row['at'])
        assert len(matches)==count
        assert ('2026-01-16T14:15:00+00:00' in matches)==(arm in ('level','both'))


def test_all_five_execution_settings_remove_identical_physical_signals():
    digest = 'fca8d7f2cb24bc5a75ed8becad5fd8e67be3b0066e6c68e07ab34c2df36738db'
    if not (s.OUTPUT/(digest+'.json')).is_file():
        pytest.skip('Requires local sensitivity replay')
    stress = s.pair.read(s.OUTPUT,digest)
    assert (stress['protocol'],stress['source'],stress['timing'])==(s.EXTRA,s.FIRST,s.DELAY)
    main = s.pair.read(s.OUTPUT,s.FIRST)
    excluded = set()
    settings = [v['impact'] for v in stress['results'].values()]
    settings.append(main['results']['2']['changes']['base_stall'])
    assert len(settings)==5
    for case in settings:
        targets = {tuple(r['key']) for r in case['rows'] if r['kind']=='REMOVED'}
        assert len(targets)==33
        excluded.update(targets)
        assert sum(D(r['net']) for r in case['rows'])==D(case['net'])
        assert all(r['kind']!='ADDED' for r in case['rows'])
    assert len(excluded)==33
