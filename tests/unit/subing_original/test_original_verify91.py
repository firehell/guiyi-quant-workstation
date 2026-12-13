from collections import Counter
from decimal import Decimal as D

import pytest

from scripts.research import subing_original_verify91 as audit


def gate(**changes):
    facts=dict(opened=4,remainder=3,prior_is_s1=True,close=D(112),high=D(110),ema=D(112),first=True,
               cross='NONE',orders=(),stronger=False)
    return audit.permitted(**(facts | changes))


@pytest.mark.parametrize('changes',[dict(remainder=2),dict(opened=5),dict(prior_is_s1=False),dict(close=D(110)),
                                    dict(close=D(113)),dict(first=False),dict(cross='GOLDEN'),dict(orders=('CLEAR',)),
                                    dict(stronger=True)])
def test_eligibility_requires_the_unique_old_s1_and_unobstructed_first_completed_break(changes):
    assert gate()
    assert not gate(**changes)


def test_frozen_89_prefix_independently_yields_the_two_eligibility_sets():
    audit.protocol()
    q=audit.prev._prepared()
    scans={}
    for ticks,frequencies in ((1,{'30m':4,'60m':4}),(2,{'30m':5,'60m':4})):
        book=audit.CONTROL.read(audit.CONTROL.OUTPUT/'accounts',audit.CONTROL.PINS[ticks])
        scans[ticks]=audit.eligibility(q,book)
        assert Counter(row['frequency'] for row in scans[ticks].values())==frequencies
        for row in scans[ticks].values():
            assert row['transfer']['safe'] and row['prior_s1']['receipts'][0][-1]==1 and row['quantity']==3
    only,=scans[2].keys()-scans[1].keys()
    assert only[0]=='JM2501' and only[-1].isoformat()=='2024-11-27T03:00:00+00:00'


def test_frozen_v2_four_account_economic_effects_and_native_prefix():
    runs=audit.study()
    for key,expected,trades,prefix in [('zero-1','-3990.399',0,385),('zero-2','-3990.399',0,321),
                                        ('one-1','-10081.008',8,140),('one-2','-9870.987',9,124)]:
        run=runs[key]
        assert D(run['delta'])==D(expected) and run['prefix']['commands']==prefix and not run['entry_gate_changes']
        assert sum(bool(r['quote'] and r['quote']['receipts']) for r in run['roots'])==trades
        assert run['economy'][1]['lots']==3 and run['economy'][1]['pending']==0
        before,after=run['recovery_clocks']
        assert before==after and len(before)==(44 if key.endswith('-1') else 33)
        if key.startswith('zero'):
            order=run['prefix']['next_commands'][1]['command']['value']['obligation']
            assert order['contract']=='JM2309' and order['reasons']==['A20_MANAGING_REVERSE_CROSS_REDUCE_ONE']
            assert len(run['changed_paths'])==2
