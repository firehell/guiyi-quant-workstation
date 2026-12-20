from dataclasses import replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from guiyi_quant.paper import FeeSchedule
from scripts.research import subing_adaptive_distance57 as d
from tests.unit.subing_original.test_account import minute


def test_same_hurdle_both_directions_requires_strictly_more_than_cost():
    fees = FeeSchedule(D(0),D(2),D(0),D(1),D(0),D(3),'source')
    terms = SimpleNamespace(multiplier=D(10),tick_size=D('.5'),fees=fees)
    for side,sign in [('LONG',1),('SHORT',-1)]:
        boundary = D(100)-sign*D('1.5')
        decision = d.estimate(side,D(100),boundary,terms)
        assert decision['hurdle']==15 and not decision['allowed']
        assert d.estimate(side,D(100),boundary-sign*D('.01'),terms)['allowed']
        assert not d.estimate(side,D(100),boundary+sign*D('.01'),terms)['allowed']
        assert not d.estimate(side,D(100),D(100)+sign*D(10),terms)['allowed']


def test_admission_cannot_use_unconfirmed_price_or_different_instrument():
    m = minute(1,day=1)
    b = m.execution.bar
    at = b.bar_end
    known = at+d.c.base.p9.TICK
    row = dict(at=at,confirmed_at=known,source='source',contract=b.physical_contract,action='OPEN_LONG',
               side='LONG',evidence='decision')
    bar = dict(bar_end=at.isoformat(),confirmed_at=known.isoformat(),trading_day=str(b.trading_day),
               source='source',quality='VERIFIED',completed=True,close=str(b.close),ema=str(b.close-1))
    assert d.examine(row,bar,m)['source']=='decision'
    with pytest.raises(ValueError,match='CLOCK_OR_SOURCE'):
        d.examine(row,dict(bar,completed=False),m)
    with pytest.raises(ValueError,match='CLOCK_OR_SOURCE'):
        d.examine(dict(row,contract='JM2305'),bar,m)
    with pytest.raises(ValueError,match='CLOCK_OR_SOURCE'):
        d.examine(row,bar,replace(m,received_at=known+d.c.base.p9.TICK))


def test_replay_nine_cost_pairs_and_reject_duplicate(tmp_path,monkeypatch):
    digest = '32f08b7342508fa4a820a56c990247e803c2185cdc5253350436bf2d668b12bb'
    data = d.read(d.OUTPUT,digest)
    ids = {(r['arm'],r['cost']):r['account'] for r in data['results']}
    store = d.c.base.entry.store
    monkeypatch.setattr(d.c.base.entry,'store',lambda path,value:store(tmp_path,value))
    assert d.evaluate(ids).stem==digest
    ids['ref','base'] = ids['ref','high']
    with pytest.raises(ValueError,match='MATRIX'):
        d.evaluate(ids)


def test_comparison_matches_paired_books():
    from hashlib import sha256
    from scripts.research import subing_adaptive_report57 as chart
    assert sha256(chart.build().encode()).hexdigest()=='f2b73715072794008ee11c797b83e705ed6876132a5e6a3ac76ad81ebed03744'


def test_shared_exclusions_not_independent_and_not_an_original_score_gain():
    from scripts.research import subing_adaptive_report57 as report
    labels = {tuple(x['key'][i] for i in (1,5,4)) for x in d.c.audit.cases()['rows']}
    exclusions = {}
    for g in d.read(d.OUTPUT,report.SUMMARY)['results']:
        r = d.read(d.OUTPUT/'accounts',g['account'])
        keys = {(x['contract'],x['side'],x['at']) for x in r['gates'] if not x['allowed']}
        assert labels.isdisjoint(keys) and exclusions.setdefault(g['arm'],keys)==keys
    assert len(labels)==14 and len(exclusions['ref'])==8
    assert exclusions['A'] < exclusions['ref']==exclusions['Q']
