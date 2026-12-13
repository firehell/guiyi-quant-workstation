from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from scripts.research import subing_original_obligations76 as audit


NOW = audit.AT('2024-01-02T03:00:00+00:00')


def classify(reasons, *, side='SHORT', status='WAIT_EVIDENCE', quantity=3, close='107',
             cross='NONE', owns=(), root=None, handover=None):
    return audit.classify(dict(status=status,reasons=reasons,frequency='15m'),side=side,quantity=quantity,
                          previous=SimpleNamespace(low=D(101),high=D(106)),
                          mark=SimpleNamespace(close=D(close),ema=D(110)),cross=cross,owns=owns,
                          root72=root,handover=handover)


def test_earlier_gap_needs_an_already_owed_clear_and_its_own_receipts():
    assert classify((audit.S1_SECOND,))[0]==audit.GAP
    order = dict(intent_id='clear',confirmed_at=(NOW+timedelta(minutes=15)).isoformat())
    assert audit.usable([order],{},NOW,NOW+audit.TICK)==[]
    clear = dict(action='CLEAR',expected=3,settled=True)
    assert classify((audit.B19,audit.FAR,audit.KEEP_EXIT),status='EXIT_INTENT',close='111',cross='GOLDEN',
                    owns=(clear,))[0]==audit.CLEAR_CONFIRMED
    assert classify((audit.FAR,audit.KEEP_EXIT),status='EXIT_INTENT',cross='GOLDEN',
                    owns=(dict(clear,settled=False),))[0]==audit.PENDING


def test_reverse_distance_and_qty_one_do_not_dismiss_other_structure_gaps():
    assert classify((audit.FAR,audit.A20_WAIT),quantity=1,cross='GOLDEN')[0]==audit.NEUTRAL
    assert classify(('JM_15M_EXIT_EPISODE_UNPROVEN',audit.A20_WAIT),quantity=1,cross='DEATH',
                    side='LONG',close='111')[0]==audit.GAP
    one = dict(action='REDUCE',expected=1,settled=True)
    assert classify((audit.FAR,'A20_MANAGING_REVERSE_CROSS_REDUCE_ONE'),status='EXIT_INTENT',cross='GOLDEN',owns=(one,))[0]==audit.FAR_COVERED
    assert classify((audit.HANDOVER,),handover='UPPER_UNSUPPORTIVE')[0]==audit.NEUTRAL
    assert classify((audit.HANDOVER,),handover='NEXT_FULL_UPPER_CLOCK_UNPROVEN')[0]==audit.GAP


def test_s1_keep_one_requires_the_specific_received_reduction():
    reasons = (audit.S1_FIRST,)
    root = dict(category='UNCONFIRMED_SIZE',keep_one_receipt=True)
    assert classify(reasons,quantity=1,root=root)[0]==audit.NEUTRAL
    assert classify(reasons,quantity=1,root=dict(root,keep_one_receipt=False))[0]==audit.GAP


def test_real_accounts_align_all_rounds_and_73_changed_obligations():
    result = audit.report()
    one,two = result['results']
    assert result['pair']['shared_openings']==171
    assert len(one['rounds'])==238 and len(two['rounds'])==196
    assert sum(row['steps'] for row in one['rounds'])==2557
    assert sum(row['steps'] for row in two['rounds'])==1908
    assert [len(x['narrow_73_changed']) for x in (one,two)]==[16,14]
    assert all(row['terminal']['settled'] for group in (one,two) for row in group['rounds'] if row['closed'])
    for book in (one,two):
        b16 = {row['anchor'][0]:row['first_gap'] for row in book['rounds'] if row['first_gap']
               and row['first_gap']['category']==audit.B16}
        assert set(b16)=={'JM2309','JM2601'}
        assert D(b16['JM2309']['low'])>D(b16['JM2309']['ema'])
        assert D(b16['JM2601']['low'])<D(b16['JM2601']['ema'])<D(b16['JM2601']['close'])
        for row in book['rounds']:
            if row['closed'] and row['first_gap']:
                assert audit.AT(row['first_gap']['known_at'])<audit.AT(row['terminal']['fill_times'][-1])
