from types import SimpleNamespace

import pytest

from scripts.research import subing_adaptive_influence58 as s


def test_scope_requires_exact_signal_contract_side_and_first_minute():
    contract,side,at = s.r.FOCUS
    signal = s.r.AT(at)
    stamp = signal+s.c.base.p9.TICK
    first = signal+s.r.grace.MINUTE
    req = dict(contract=contract,side=side,confirmed_at=stamp)
    assert s.target(SimpleNamespace(**req),first)
    for delta in [dict(contract='JM2505'),dict(side='SHORT'),dict(confirmed_at=signal)]:
        assert not s.target(SimpleNamespace(**dict(req,**delta)),first)
    assert not s.target(SimpleNamespace(**req),first+s.r.grace.MINUTE)


def test_open_round_must_not_be_subtracted_as_closed():
    legs = [('JM2501','LONG','OPEN',4,'100','1','open','0'),
            ('JM2501','LONG','REDUCE',1,'110','1','close','10')]
    with pytest.raises(ValueError,match='UNFINISHED'):
        s.closed_net(legs)
    legs.append(('JM2501','LONG','CLEAR',3,'90','2','close','-30'))
    assert s.closed_net(legs)==-24


def test_omission_receipts_are_reconciled_to_actual_legs():
    summary = s.r.holding.read(s.OUTPUT,'b7683fb93fe5c20406d891a68085abbba8884254e9fd5590d5e01d4645c1b5de')
    assert summary['protocol']==s.PLAN and summary['source']==s.SOURCE
    for cost in s.COSTS:
        item = summary['results'][cost]
        only, = item['paths']
        assert s.closed_net(only['before'])==-s.r.D(only['realized_delta'])
        assert s.r.D(item['without_by_replay'])==s.r.D(item['without_by_subtraction'])
        assert s.r.D(item['other_cash'])==s.r.D(item['floating_change'])==0
