from types import SimpleNamespace

import pytest

from scripts.research import subing_original_replay84 as replay


def test_plan_and_accounts_are_distinct():
    replay.protocol()
    assert tuple(replay.PINS)==replay.RUNS
    assert all(tuple(items)==replay.ANCHORS for items in replay.SINGLES.values())
    ids = list(replay.PINS.values())+[v for group in replay.SINGLES.values() for v in group.values()]
    assert len(set(ids))==9 and set(ids).isdisjoint(replay.chain.PINS.values())


def pair(verdict,status):
    row = dict(contract='JM2501',side='SHORT',at='t',known_at='t+1')
    return dict(row,verdict=verdict,opening=dict(reason=replay.discipline.P17),p7=dict(candidate=None)),dict(
        row,status=status)


@pytest.mark.parametrize('verdict,status',[
    ('OCCUPIED_OR_SAME_CLOCK',replay.chain.pause.OCCUPIED),
    ('P7_SAME_TRADING_DAY',replay.chain.base.p7.STREAK),
    ('P7_PAUSE_CURRENT_COMPLETION_REQUIRED',replay.chain.base.p7.STREAK),
    ('RECHECK_ORDER_PRECONDITIONS','QUEUED')])
def test_account_must_follow_discipline(verdict,status):
    review,attempt = pair(verdict,status)
    replay.authorize(review,attempt,None,'test')
    with pytest.raises(ValueError,match='ADMISSION'):
        replay.authorize(review,dict(attempt,status='FILLED'),None,'test')
    for field in ('contract','side','at','known_at'):
        with pytest.raises(ValueError,match='ATTEMPT_CLOCK'):
            replay.authorize(review,dict(attempt,**{field:'other'}),None,'test')
    with pytest.raises(ValueError,match='EXTRA_REVIEW'):
        replay.authorize(review,attempt,('x',True),'test')
    with pytest.raises(ValueError,match='RANGE'):
        replay.authorize(dict(review,opening=dict(reason='UNKNOWN')),attempt,None,'test')


def test_uncertified_pause_recovery_is_rejected():
    review,attempt = pair('P7_REVIEW_RECOVERY_OPPORTUNITY','QUEUED')
    for receipt in (None,(SimpleNamespace(source_identity='wrong'),True),('x',False)):
        with pytest.raises(ValueError,match='P7_RECEIPT'):
            replay.authorize(review,attempt,receipt,'test')


def test_physical_archives_and_shared_parity():
    if not (replay.OUTPUT/'accounts'/(next(iter(replay.PINS.values()))+'.json')).exists():
        pytest.skip('requires the offline account bundle')
    _,strict = replay.paired(replay.chain.STRICT,1)
    evidence = replay.shared_evidence(strict,False)
    assert len(evidence['common'])==2
    first = evidence['common'][0]
    first['at'] = first['confirmed_at']
    with pytest.raises(ValueError,match='JM_CLOCK'):
        replay.shared_evidence(strict,False)
    for t,delta in [(1,'0'),(2,'-450.045')]:
        before,after = replay.paired(replay.chain.PROBE,t)
        assert replay.D(after['settled_net'])-replay.D(before['settled_net'])==replay.D(delta)
        assert len(after['preflight'])==341


def test_singles_have_a_certified_end_and_cannot_borrow_the_parent_digest():
    if not (replay.OUTPUT/'accounts'/(next(iter(replay.PINS.values()))+'.json')).exists():
        pytest.skip('requires the offline account bundle')
    for t,pins in replay.SINGLES.items():
        for at,pin in pins.items():
            new = replay.read(replay.OUTPUT/'accounts',pin)
            old = replay.episodes.episode(t,at)
            replay.check_single(new,old,at,t)
            with pytest.raises(ValueError,match='SINGLE_FLAT'):
                replay.check_single(dict(new,pending_orders=1),old,at,t)
            with pytest.raises(ValueError,match='SINGLE_ORIGIN'):
                replay.check_single(dict(new,signals=new['proof']),old,at,t)


def test_cost_view_covers_every_application_and_binds_final_singles():
    from scripts.research import subing_original_view84 as view
    if not (replay.OUTPUT/(view.RESULT+'.json')).exists():
        pytest.skip('requires the verified offline study')
    result = replay.read(replay.OUTPUT,view.RESULT)
    for t,pins in replay.SINGLES.items():
        assert [s['account'] for s in result['singles'][str(t)]]==list(pins.values())
    text = view.render()
    assert text.count('<tr><td>')==341 and text.count('<details>')==9
    assert view.RESULT+'.json' in text and text.count('<polyline')==2
    assert '2023-01-03' in text and '2026-03-31' in text
