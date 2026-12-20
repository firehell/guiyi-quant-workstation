"""Isolated mechanical tests. Nothing in this module supplies historical evidence."""
from dataclasses import replace
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest
from guiyi_quant.paper import FeeSchedule

from scripts.research import subing_original_route93 as route
from scripts.research import subing_original_management87 as candidate
from tests.unit.subing_original import test_original_forward93 as signals
from tests.unit.subing_original.test_account import minute

ONE = timedelta(minutes=1)


def fixture(day):
    tape, cross, cal = signals.make_example(day)
    cross = dict(cross,height=str(float(cross['height'])))  # Same spelling as the physical crossing producer.
    s, = cal.sessions
    start = s.start
    cal = replace(cal,sessions=(replace(s,end=start+90*ONE),))
    rows = tape.rows
    rows['15m'].insert(0,dict(signals._bar(start-ONE,1280,1284,'0'),phase='LISTING_PREFIX'))
    for f in ('30m','60m'):
        for r in rows[f]:
            if r['trading_day']!=str(day):
                r['phase']='LISTING_PREFIX'
    rows['15m'].extend(signals._bar(start+i*ONE,px,ema,'-2') for i,px,ema in (
        (60,1271,1277),(75,1281,1278),(90,1282,1279)))
    for f in ('30m','60m'):
        rows[f].extend(signals._bar(start+i*ONE,px,1275,'-2') for i,px in ((60,1271),(90,1282)))
    rows['1d'] = [signals._bar(start+90*ONE,1282,1279,'-2')]
    item = dict(product='jm',physical_contract=tape.contract,crossings={'15m':[cross]},
                frequencies={f:dict(bars=r) for f,r in rows.items()})
    cls = route.chain.base.management.PhysicalEvidence
    physical = cls.__new__(cls)
    physical._index(item,route.chain.digest(item),{f:dict(owned_status='VERIFIED') for f in rows})
    minutes = []
    for i in range(1,91):
        end = start+i*ONE
        close = (1278,1270,1258,1271,1281,1282)[(i-1)//15]
        if i in (46,61,76):
            close = {46:1258,61:1271,76:1281}[i]
        x = minute(1,contract=cal.contract)
        b = replace(x.execution.bar,open=D(close),close=D(close),high=D(close+4),low=D(close-4),trading_day=day,bar_end=end,confirmed_at=end,
                    session_open_at=start,session_close_at=start+90*ONE,
                    source_identity=signals._source('unit-minute'+end.isoformat()))
        fee = FeeSchedule(D('.0001'),D(0),D('.0001'),D(0),D('.0001'),D(0),'unit-fee')
        facts = replace(x.execution.facts,fees=fee,trading_day=day,prev_settlement=D(1270),limit_up=D(1500),limit_down=D(1100))
        minutes.append(replace(x,execution=replace(x.execution,bar=b,facts=facts),
                               received_at=end,facts_known_at=start-ONE))
    ex = SimpleNamespace(calendar=(cal,),rank1_by_day={day:cal.contract},minutes=tuple(minutes),
                         settlement={day:D(1282)},sources={'snapshot':route.chain.digest(('test-only',day))})
    return ex,{cal.contract:physical},start


def prepare(tmp_path,day=date(2026,12,15)):
    class TestRoute(route.Replay):
        directory = tmp_path
    q = fixture(day)
    return TestRoute(q),q


def test_completed_signal_to_native_fills_and_restore(tmp_path):
    run,q = prepare(tmp_path)
    run.drive()
    assert [r['action'] for r in run.visited]==['OPEN_SHORT']
    assert len(run.reviews)==len(run.attempts)==1
    assert run.attempts[0]['status']=='QUEUED'
    assert [(f.action,f.quantity,f.bar_end) for f in run.book.fills]==[
        ('OPEN',4,q[2]+46*ONE),('REDUCE',1,q[2]+61*ONE),('CLEAR',3,q[2]+76*ONE)]
    assert not run.book.positions and not run.book.pending_exits
    report = route.chain.wire(route.chain.h.c.audited_report(run))
    restored = route.audit.restore_native(report,q[0],1)
    assert (restored['fills'],restored['quantity'])==(3,0)
    assert restored['equity']==run.book.cash


def test_true_review_clock_blocks_the_same_fixture_before_activation(tmp_path):
    run,_ = prepare(tmp_path,date(2026,12,10))
    run.drive()
    assert [r['action'] for r in run.visited]==['WAIT_EVIDENCE']
    assert not run.book.fills and not run.attempts


def test_no_direct_open_no_candidate_manager_no_decision_rewrite(tmp_path):
    run,q = prepare(tmp_path)
    row, = run.rows.values()
    assert not run.confirm_original(q[0].minutes[44],row)
    assert not run.probes
    with pytest.raises(ValueError):
        candidate.install(run,candidate=run.arm)
    run.rows[row['at']] = dict(row,action='WAIT_EVIDENCE')
    with pytest.raises(ValueError,match='PREFIX_OR_EXECUTION'):
        run.drive()
    assert not run.book.fills and not run.attempts


@pytest.mark.parametrize('minute_no,quantity,pending',[
    (45,0,None),(46,4,None),(60,4,'REDUCE'),(61,3,None),(75,3,'CLEAR'),(76,0,None)])
def test_cold_resume_before_and_after_each_receipt(tmp_path,minute_no,quantity,pending):
    original,q = prepare(tmp_path)
    witness = original.through(minute_no).checkpoint()
    restored = type(original).recover(q,witness)
    manager = restored.managers[signals.CONTRACT]
    assert manager.state.quantity==quantity
    assert (manager.pending.action if manager.pending else None)==pending
    assert bool(restored.book.pending_opens)==(minute_no==45)
    assert restored.drive().checkpoint()==original.drive().checkpoint()
    assert len(restored.book.fills)==3 and not restored.book.positions
    assert restored.book.fills==original.book.fills and restored.book.cash==original.book.cash


def test_restart_must_match_pending_state_and_source(tmp_path):
    run,q = prepare(tmp_path)
    state = run.through(60).checkpoint()
    for patch in (dict(offset=61),dict(run='foreign'),dict(managers='missing'),dict(ledger='wrong')):
        with pytest.raises(ValueError,match='RESTART_PREFIX|RUN'):
            type(run).recover(q,dict(state,**patch))
    with pytest.raises(ValueError,match='MINUTE_SEQUENCE'):
        run.advance((run.minutes[59],))


def test_target_above_exchange_limit_is_a_rejection_not_a_replay_failure(tmp_path):
    run,q = prepare(tmp_path)
    ex = q[0]
    ex.minutes = tuple(replace(m,maximum_order=3) for m in ex.minutes)
    limited = type(run)(q).drive()
    assert limited.visited[0]['action']=='OPEN_SHORT'
    assert limited.reviews[0]['verdict']=='P6_NOT_ESTABLISHED'
    assert limited.attempts[0]['status']!='QUEUED'
    assert not limited.book.fills and not limited.book.order_events and not limited.book.pending_opens
    assert limited.offset==90


def test_same_fixture_in_shared_and_single_accounts(tmp_path):
    from scripts.research import subing_original_portfolio93 as shared
    from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy
    single,q = prepare(tmp_path)
    single.drive()
    key = signals.CONTRACT
    book = shared.p9.Account('shared-unit-only',ResearchPolicy(('jm','rb')),calendar=q[0].calendar)
    tape = single.segments[key][0]
    cross, = single.visited
    both = shared._Route(book,{key:tape},{(key,'15m',cross['at']):cross['source']},route.forward.load_library())
    for minute in q[0].minutes:
        both.advance(MinuteBatch((minute,)))
    assert [r['admission'] for r in both.reads]==single.visited
    def legs(account):
        return [(f.action,f.quantity,f.price,f.gross,f.fee,f.bar_end,f.fill_at) for f in account.fills]
    assert len(book.fills)==3 and legs(book)==legs(single.book) and book.cash==single.book.cash
    assert not book.pending_exits and not book.positions


def test_interruption_after_fill_cannot_publish_inconsistent_restart_state(tmp_path):
    run,q = prepare(tmp_path)
    witness = run.through(45).checkpoint()
    process = run._process

    def interrupted(batch):
        process(batch)
        raise RuntimeError('interruption after fill')

    run._process = interrupted
    with pytest.raises(RuntimeError,match='after fill'):
        run.through(46)
    assert len(run.book.fills)==1
    with pytest.raises(ValueError,match='EMPTY_OR_PARTIAL'):
        run.checkpoint()
    with pytest.raises(ValueError,match='RECOVERY_REQUIRED'):
        run.drive()
    resumed = type(run).recover(q,witness).drive()
    assert [f.quantity for f in resumed.book.fills]==[4,1,3]
