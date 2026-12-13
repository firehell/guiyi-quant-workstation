from collections import Counter
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_verify89 as audit


@pytest.mark.parametrize('ticks,counts',[(1,(3,6,1)),(2,(2,4,0))])
def test_rebuild_87_first_breaks_from_physical_minutes(ticks,counts):
    orig=audit.old_version
    report=orig.read(orig.OUTPUT/'accounts',orig.PINS[ticks])
    execution,factors,_=audit._prepared()
    market=audit.OUT.replay.Market(execution,factors)
    paths,_=audit.prior.receipt_paths(report)
    points=audit.first_previous_low(paths,market,report)
    c=Counter(r['reason'] for r in points.values())
    assert (c[audit.REDUCE],c[audit.ZERO],c['PRESERVE_STRONGER_ACTION'])==counts
    for r in points.values():
        assert r['current_minutes']['end']==r['at']
        assert r['previous_minutes']['end']<r['at']
        assert r['current_minutes']['ohlcv'][3]<r['previous_minutes']['ohlcv'][2]


def test_zero_whole_lot_and_same_clock_protections_consume_separate_states():
    assert audit.disposition(D(110),D(109),3,'NONE',(),False)==audit.ZERO
    assert audit.disposition(D(110),D(109),4,'NONE',(),False)==audit.REDUCE
    assert audit.disposition(D(110),D(109),1,'DEATH',(),False)=='PRESERVE_STRONGER_ACTION'
    assert audit.disposition(D(110),D(109),4,'NONE',(),True)=='PRESERVE_STRONGER_ACTION'
    assert audit.disposition(D(110),D(109),4,'NONE',('already-pending',),False)=='PRESERVE_STRONGER_ACTION'
    assert audit.disposition(D(110),D(110),4,'NONE',(),False)=='NO_STRICT_ABOVE_EMA'
