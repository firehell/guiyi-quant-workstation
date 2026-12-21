from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from hashlib import sha256
import json

import pytest

from scripts.research import subing_adaptive_adjacent60 as a


def setup(product='jm', frequency='15m'):
    at = datetime(2025, 10, 8, 2, tzinfo=timezone.utc)
    old = dict(action='DO_NOT_OPEN', before='DO_NOT_OPEN', category='ABANDON', first=a.VETO, geometry='NEAR')
    prior = dict(bar_end=at-timedelta(minutes=30), known=at-timedelta(minutes=29),
                 previous_known=at-timedelta(minutes=59), source='upper', previous_source='previous-upper',
                 frequency=a.PERIOD[frequency], product=product, contract=product.upper()+'2601',
                 close=D(105), ema=D(100))
    proof = dict(at=at, known=at+timedelta(microseconds=1), close=D(99), ema=D(103), slope=D('-1'),
                 product=product, frequency=frequency, side='SHORT', contract=prior['contract'],
                 source='target', previous_source='previous-target', prior=prior)
    return old, proof


def test_only_reclassifies_observe_without_new_entry():
    old, proof = setup()
    new, gate = a.explain(old, proof)
    assert new['action']=='OBSERVE' and gate['changed']
    assert gate['prior_close_minus_ema']==5 and gate['current_close_minus_prior_ema']==-1
    qualified = dict(old, action='OPEN_SHORT', first='NEAR')
    assert a.explain(qualified, proof)[0]==qualified
    assert a.explain(dict(old, geometry='FAR'), proof)[0]['action']=='DO_NOT_OPEN'
    assert a.explain(old, dict(proof, close=D(100)))[0]==old
    assert a.explain(old, dict(proof, slope=D('0')))[0]==old


@pytest.mark.parametrize(('product','freq','changes'), [('jm','30m',True),('sa','30m',True),
                                                         ('jm','60m',False),('jm','5m',False)])
def test_scope_keeps_explicit_a25_a32_and_marks_sa_transfer(product, freq, changes):
    old, proof = setup(product,freq)
    new, gate = a.explain(old,proof)
    assert gate['changed'] is changes
    assert (new['action']=='OBSERVE') is changes
    if product=='sa':
        assert gate['scope']=='SA_TRANSFER_HYPOTHESIS'
    if freq=='60m':
        assert gate['reason']=='PRESERVE_A25_JM60_DAILY_VETO'


def test_strict_prior_does_not_admit_same_time_or_other_contract():
    old, proof = setup()
    prior = proof['prior']
    for bad in (None,dict(prior,contract='JM2509'),dict(prior,known=proof['at']),dict(prior,previous_source='')):
        new, gate = a.explain(old,dict(proof,prior=bad))
        assert new==old and gate['reason']=='REQUIRED_MARKET_PROOF_UNAVAILABLE'


def test_frozen_scope_score_pair_and_opening_set(tmp_path):
    path = a.study(tmp_path)
    raw = path.read_bytes()
    assert path.stem==sha256(raw).hexdigest()
    outcome = json.loads(raw)
    assert outcome['independent_score'] is None
    assert len(outcome['answered']['rows'])==35
    assert sum(bool(row['equal']) for row in outcome['answered']['rows'])==32
    assert outcome['answered']['group_sizes']['v']==6
    u01, = [row for row in outcome['answered']['rows'] if row['cases']==['U01']]
    assert (u01['actual'],u01['equal'],u01['revised_actual'],u01['revised_equal'])==(
        'OPEN_SHORT','OPEN_SHORT','DO_NOT_OPEN','OPEN_SHORT')
    folds = outcome['folds']['rows']
    assert len(folds)==806
    assert {tuple(r['key']) for r in folds if r['before']['action'].startswith('OPEN_')} == {
        tuple(r['key']) for r in folds if r['after']['action'].startswith('OPEN_')}
    assert sum(r['after']['action'].startswith('OPEN_') for r in folds)==207
