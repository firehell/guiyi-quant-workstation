from itertools import product

import pytest

from scripts.research import subing_original_vote98 as vote


MARKET = 'f9a9beb3fb692df4b16131108bdc526106201d44145c182c996aa17630305da6'
CASES = 'ea95b9ae6d48cc54ec6e41324d8ec5eef8d9a7e63e9ab1ce6ca348a15d768496'


def test_all_three_way_vote_combinations():
    for states in product(vote.DECISIONS,repeat=3):
        near,far = states.count('NEAR'),states.count('FAR')
        expected = 'NEAR' if near>=2 else 'FAR' if far>=2 else 'UNPROVEN'
        assert vote.decide(dict(zip(vote.MODELS,states,strict=True)))==expected


def test_reject_absent_unknown_or_extraneous_voters():
    good = dict(rank59='NEAR',rms92='NEAR',rank96='UNPROVEN')
    for malformed in (dict(rank59='NEAR',rms92='NEAR'), dict(good,rank96='MIDDLE'), dict(good,other='FAR')):
        with pytest.raises(ValueError,match='VOTES'):
            vote.decide(malformed)


@pytest.mark.skipif(not (vote.OUTPUT/'market'/f'{MARKET}.json').is_file(),
                    reason='Requires the local immutable research reports')
def test_market_seal_equal_to_recomputed_physical_tape():
    original = vote.load_market(MARKET)
    assert original==vote.market()
    assert len(original)==1379 and all(stamp==r['at'] and stamp<r['confirmed_at'] for stamp,r in original.items())
    changes = [r for r in original.values() if r['gap']=='D3' and
               (r['votes']['rank59']=='NEAR')!=(r['verdict']=='NEAR')]
    assert len(changes)==6 and all(r['votes']['rank59']=='NEAR' for r in changes)
    assert sum(r['gap']=='D3' and r['verdict']=='NEAR' for r in original.values())==335


@pytest.mark.skipif(not (vote.OUTPUT/'cases'/f'{CASES}.json').is_file(),
                    reason='Requires the local immutable research reports')
def test_recomputed_charts_have_no_labels_and_scope_is_post_seal(tmp_path,monkeypatch):
    approved = vote.OUTPUT
    cases = vote.io.read(approved/'cases',CASES)
    assert set(cases['rows'][0]).isdisjoint({'human','case_ids','answers'})
    assert cases['rows']==vote._wire(vote.cases())
    for kind,pin in (('market',MARKET),('cases',CASES)):
        directory = tmp_path/kind
        directory.mkdir()
        name = f'{pin}.json'
        (directory/name).write_bytes((approved/kind/name).read_bytes())
    monkeypatch.setattr(vote,'OUTPUT',tmp_path)
    result = vote.io.read(tmp_path,vote.review(MARKET,CASES))
    assert {key:result['stats']['all']['vote'][key] for key in ('correct','errors','unproven')} == {
        'correct':42,'errors':9,'unproven':3}
    assert result['actions']['reports']['all']['revised']['union']['counts']==dict(n=80,rank59=49,vote=49)
    assert not any(r['vote']!=r['rank59'] for r in result['actions']['rows'])
