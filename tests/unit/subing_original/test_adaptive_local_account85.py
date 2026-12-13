from datetime import timedelta

import pytest

from scripts.research import subing_adaptive_local_account85 as m


def frame(height='3',verdict='MIDDLE'):
    at = m.AT('2024-01-02T02:00:00+00:00')
    refs = [dict(at=at-timedelta(hours=i),known_at=at-timedelta(hours=i)+timedelta(microseconds=1),height=h)
            for i,h in [(2,'-4'),(1,'2')]]
    row = dict(at=at,confirmed_at=at+timedelta(microseconds=1),contract='JM2405',source='raw',side='LONG',
               higher=[],range_reason=m.base.discipline.P17,range_exit=at,action='WAIT_EVIDENCE',
               reason='A24_SIGNED_GEOMETRY_UNPROVEN',height=height,day='2024-01-02',gap='D3')
    ref = dict(row,aligned=True,evidence='ref')
    scale = dict(policy=m.local.POLICY,contract=row['contract'],bar_end=at,known_at=row['confirmed_at'],
                 frequency='15m',target_source='raw',direction='LONG',previous_source='prev',count=2,
                 verdict=verdict,references=refs,height=height,reason='local',
                 references_sha256=m.digest((m.local.POLICY,refs)))
    return row,ref,scale


def apply(row,ref,scale):
    return m.local_action(row,ref,dict(scale,source=m.digest(scale)))


@pytest.mark.parametrize('height,label,action',[
    ('-1','NEAR','OPEN_LONG'),('2','MIDDLE','OBSERVE'),('3','MIDDLE','OBSERVE'),
    ('-4','MIDDLE','OBSERVE'),('-5','FAR','DO_NOT_OPEN')])
def test_local_prior_pair(height,label,action):
    row,ref,scale = frame(height,label)
    assert apply(row,ref,scale)['action']==action
    for r in (row,ref):
        r.update(action='DO_NOT_OPEN',reason='A16')
    veto = apply(row,ref,scale)
    assert (veto['action'],veto['reason'])==('DO_NOT_OPEN','A16')


def test_time_identity_and_opening_range():
    row,ref,scale = frame('1','NEAR')
    for r in (row,ref):
        r.update(range_reason='P18_UNPROVEN',range_exit=None,gap='D3_AND_OPENING')
    assert apply(row,ref,scale)['action']=='WAIT_OPENING_RANGE'
    for key in ('contract','direction','target_source'):
        with pytest.raises(ValueError,match='TARGET'):
            apply(row,ref,dict(scale,**{key:'other'}))
    with pytest.raises(ValueError,match='LABEL'):
        apply(row,ref,dict(scale,verdict='FAR'))
    with pytest.raises(ValueError,match='WITNESSES'):
        apply(row,ref,dict(scale,height='0.8'))
    scale['references'][1]['known_at']=row['at']
    with pytest.raises(ValueError,match='CLOCK'):
        apply(row,ref,scale)


def test_upper_bound_even_with_physical_month_and_signed_side():
    samples = [dict(case_ids=[str(i)],human=label,key=['jm','JM2401','15m',None,None,'LONG'],
                    rank59='FAR',verdict='FAR',decision=dict(height=h))
               for i,(label,h) in enumerate([('NEAR','-2'),('FAR','-8'),('FAR','-9'),('NEAR','2')])]
    result = m.resolution(samples)
    assert (result['total'],result['ceiling'])==(4,3)
    assert len(result['conflicts'])==1


def test_frozen_replay_and_post_account_calibration():
    m.protocol()
    if not (m.OUTPUT/(m.REPORT+'.json')).exists():
        pytest.skip('needs sealed development accounts')
    report = m.read(m.OUTPUT,m.REPORT)
    calibration = m.reviewed(report)
    assert calibration['geometry']['ceiling']==24
    for t,pin in m.PINS.items():
        old = m.base.paired(m.chain.PROBE,t)[1]
        current = m.read(m.OUTPUT/'accounts',pin)
        assert m.verify_pair(old,current,t)==report['changes']
        assert m.wire(m.quarterly(report['stats'][str(t)]['metrics']))==report['stats'][str(t)]['quarter_sensitivity']
        assert len(calibration['paths'][str(t)])==14
        with pytest.raises(ValueError,match='IDENTITY'):
            m.verify_pair(old,dict(current,proof=m.GEOMETRY),t)
