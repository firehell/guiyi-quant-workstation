from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_pair96 as pair
from scripts.research import subing_original_replay96 as replay


def test_no_candidate_handoff_on_original():
    assert replay.ARM not in (replay.chain.PROBE,replay.chain.STRICT)
    assert replay.Replay.probes=={replay.ARM:replay.rank.POLICY}
    for installer in (replay.ref.manager.install,replay.quarter.install):
        run = replay.Replay.__new__(replay.Replay)
        run.arm = replay.ARM
        with pytest.raises(ValueError):
            installer(run)
        with pytest.raises(ValueError):
            installer(run,candidate=replay.chain.STRICT)


def test_partition_by_signal_keeps_nofill_distinct_from_zero_net():
    old = ({1:D(2),2:D(0),3:None},{1:D(1),2:None,3:D(-2)})
    new = ({1:D(1),2:None,4:D(2)},{1:D(-1),2:None,4:None})
    parts = pair.compare(old,new)['parts']
    assert parts['BOTH']==dict(count=2,delta89=-1,delta96=-2,change=-1,different_net_or_fill=2)
    assert parts['ONLY_89']['change']==2
    assert parts['ONLY_96']['change']==-2
    with pytest.raises(ValueError,match='SAME_PROPOSALS'):
        pair.compare(old,(new[0],old[1]))


def test_exact_round_match_against_signal_and_actual_attempt():
    key = 'JM2405','LONG','2024-01-04T02:00:00+00:00'
    r = dict(contract=key[0],side=key[1],at=key[2],action='OPEN_LONG')
    b = dict(signal_decisions=[r],attempts=[r],settled_net='0')
    assert pair.panel(b,[])=={key:None}
    assert pair.panel(b,[SimpleNamespace(anchor=key,net=D(0))])=={key:D(0)}
    with pytest.raises(ValueError,match='ATTEMPT_KEYS'):
        pair.panel(dict(b,attempts=[]),[])
    with pytest.raises(ValueError,match='FILLED_KEYS'):
        pair.panel(b,[SimpleNamespace(anchor=('JM2409',*key[1:]),net=D(0))])
