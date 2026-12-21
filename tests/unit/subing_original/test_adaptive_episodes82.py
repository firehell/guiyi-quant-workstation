from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_episodes82 as replay


def test_nested_coverage_requires_a_closed_path_and_a_shared_anchor():
    def row(clean, handover, shape):
        return dict(continuous='FILLED', grade='DIRECT_MATCH', shape=shape, support=True, robust=False,
                    path=dict(complete=clean,full=clean,transferred=handover))
    one = {1:row(True,True,'a'),2:row(True,True,'b'),3:row(True,True,'c')}
    two = {1:row(False,True,'a'),2:row(True,False,'d'),4:row(True,True,'c')}
    result = replay.stages([one,two],'continuous')
    assert result['opened']['same_keys']==[1]
    assert result['complete']['n']==1 and not result['full']['same_keys']
    assert result['transfer']['n']==0
    assert not replay.covered(dict(closed=False,first_gap=None))
    assert not replay.covered(dict(closed=True,first_gap={'at':'earlier'}))


archive = pytest.mark.skipif(not all((replay.OUTPUT/'index'/(v+'.json')).is_file()
                                     for v in replay.PINS.values()),reason='Fixed isolated ledgers required')


@archive
def test_cash_account_cannot_reuse_identity_or_replace_month_clock_or_action():
    run = replay.episode(1)
    signal, = run['signal_decisions']
    other = dict(run,run_id='distinct')
    replay.compare(signal,run,other,1)
    for fake in (dict(signal,contract='JM2609'),dict(signal,at='2026-03-02T03:31:00+00:00'),
                 dict(signal,action='WAIT_EVIDENCE')):
        with pytest.raises(ValueError,match='SAME_SIGNAL'):
            replay.compare(fake,run,other,1)
    with pytest.raises(ValueError,match='SAME_SIGNAL'):
        replay.compare(signal,run,run,1)
    with pytest.raises(ValueError,match='SAME_SIGNAL'):
        replay.compare(signal,run,other,2)
    assert replay.episode(1,replay.AT('2026-03-02T11:30:00+08:00'))==run


@archive
def test_template_remains_empty_after_alternating_anchors(monkeypatch):
    q = replay.chain.h.prepare(market_only=True)
    raw = replay.prepare(q)
    factory = replay.Factory(q,raw,1)
    monkeypatch.setattr(replay,'store',lambda _,row:SimpleNamespace(stem=replay.digest(replay.wire(row))))
    for at in (replay.MARCH,replay.QUESTIONS[1],replay.MARCH):
        assert factory.run(at)==replay.index(1)[at]
    assert not factory.template.book.positions and not factory.template.book.tape


@archive
def test_all_692_receipts_against_the_same_market_and_existing_books():
    pin = replay.study().stem
    assert pin=='b404e3f1c2921df6fb004169b152785c4a30b4fce84ac31649ce79e193295bec'
    result = replay.read(replay.OUTPUT,pin)
    assert not result['independent_score'] and len(result['rows'])==341
    assert sum(result['strict']['actions'].values())==1379
    common = result['summary']['both']
    assert common['continuous']['transfer']['same']['n']==11
    assert common['isolated']['complete']['n']==191
    assert common['isolated']['transfer']['same']['robust']==0
    assert replay.Counter(x['group'] for x in result['changes'])==dict(
        SAME_LEG_SCHEDULE=156,SAME_OBLIGATION_QUOTE_DELAY=77,MANAGEMENT_OBLIGATION_CHANGED=3)
    focus, = [x for x in result['rows'] if x['anchor'][-1]==replay.MARCH.isoformat()]
    for run in (focus['one'],focus['two']):
        assert run['continuous']=='SAME_CLOCK_CHANGE_OR_OCCUPIED' and run['isolated']=='FILLED'
        assert run['path']['complete'] and run['path']['steps']==9 and run['path']['transferred']
        assert not run['path']['full']
