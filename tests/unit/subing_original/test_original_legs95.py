from dataclasses import asdict, replace
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from guiyi_quant.subing_original.account import MinuteBatch

from scripts.research import subing_original_legs95 as m
from tests.unit.subing_original.test_account import clear
from tests.unit.subing_original.test_adaptive_timing61 import book_and_request, timed_row


def seed(pair,end=25):
    old,request = book_and_request(session_end=end)
    policy = m.split.Policy(**dict(asdict(old.policy),slippage_ticks=pair[0],exit_ticks=pair[1]))
    book = m.Account('mixed95-test',policy,calendar=old.calendar)
    for command in old.tape:
        book.apply(command)
    return book,request


@pytest.mark.parametrize('pair',m.split.SPLITS)
def test_mixed_stop_quote_and_recovery(pair):
    native,request = seed(pair)
    entry,exit_ticks = pair
    _,plan = native.plans[request.decision_id]
    assert plan.exit_with_slippage==D(85)-exit_ticks
    before,after = timed_row(16),timed_row(17,close=101)
    native.apply(MinuteBatch((before,)))
    native.apply(clear(native,before.received_at+m.split.base.p9.TICK))
    native.apply(MinuteBatch((after,)))
    assert [x.price for x in native.fills]==[D(100)+entry,D(101)-exit_ticks]
    assert native.policy.slippage_ticks==entry and native.policy.exit_ticks==exit_ticks
    restored = m.Account(native.run_id,native.policy,calendar=native.calendar)
    for command in native.tape:
        restored.apply(command)
    assert restored.fills==native.fills and not restored.positions


def test_no_timing61_expiration_on_session_last_minute():
    native,_ = seed((1,2),16)
    native.apply(MinuteBatch((timed_row(16,session_end=16),)))
    assert len(native.fills)==1 and native.fills[0].price==101


def test_mixed_outside_quote_keeps_exit_and_restores_entry_ticks():
    native,_ = seed((1,2))
    before,after = timed_row(16),timed_row(17)
    native.apply(MinuteBatch((before,)))
    native.apply(clear(native,before.received_at+m.split.base.p9.TICK))
    bar = after.execution.bar
    after = replace(after,execution=replace(after.execution,bar=replace(bar,low=bar.close-D(1))))
    native.apply(MinuteBatch((after,)))
    assert native.pending_exits and native.policy.slippage_ticks==1
    native.apply(MinuteBatch((timed_row(18),)))
    assert not native.positions and native.fills[-1].price==98


def test_journal_requires_fresh_account():
    native,_ = seed((1,2))
    with pytest.raises(ValueError,match='FRESH_ACCOUNT'):
        m.audit.restore_account(dict(run_id=native.run_id),None,native)


def test_components_require_actual_chronology_and_count_unclosed_lots():
    first = timed_row(16)
    b = first.execution.bar
    contract = b.physical_contract
    market = SimpleNamespace(rows={(contract,b.bar_end):first},end=first,
                             execution=SimpleNamespace(physical_settlement={(contract,b.trading_day):D(103)}))
    leg = dict(fill_at=b.bar_end.isoformat(),contract=contract,action='OPEN',quantity=4,fee='2')
    path = SimpleNamespace(side='SHORT',quantity=lambda t:4,closed=None,contract=contract)
    trade = SimpleNamespace(path=path,legs=[leg],settled=D(-162))
    assert m.components(trade,market,(1,2))==dict(mark=-120,slippage=-40,fees=-2)
    with pytest.raises(ValueError,match='ROUND_BRIDGE'):
        m.components(trade,market,(2,1))


def test_invalid_legs_and_model_rejected_before_data():
    for pair in ((True,1),(2,3),(-1,2),(0,1)):
        with pytest.raises(ValueError,match='SCOPE'):
            m.initialize(None,m.ref,None,pair)
    with pytest.raises(ValueError,match='SCOPE'):
        m.initialize(None,None,None,(1,2))


@pytest.mark.parametrize('key,value,reason',[
    ('equity','123','RESTORE_TERMINAL'),
    ('ending_lots',1,'RESTORE_TERMINAL'),
    ('pending_orders',1,'RESTORE_TERMINAL'),
    ('slippage_ticks',2,'RESTORE_COST'),
    ('fee_factor','2','RESTORE_COST'),
    ('settlement','1281','RESTORE_MARK'),
])
def test_reject_untrusted_replay_summary(tmp_path,key,value,reason):
    from tests.unit.subing_original.test_original_route93 import prepare
    run,q = prepare(tmp_path)
    run.drive()
    report = m.chain.wire(m.chain.h.c.audited_report(run))
    report['slippage_ticks'] = 1
    target = report['daily'][-1] if key in ('equity','settlement') else report
    target[key] = value
    with pytest.raises(ValueError,match=reason):
        m.audit.restore_native(report,q[0],1)
