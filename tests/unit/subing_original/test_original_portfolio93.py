from datetime import date, timedelta
from decimal import Decimal as D

from guiyi_quant import subing_original_risk27 as p9
from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
from guiyi_quant.subing_original.account import ExecutionMinute, MinuteBatch, ResearchPolicy
from scripts.research import subing_original_forward93 as forward
from scripts.research import subing_original_portfolio93 as routing
from tests.unit.subing_original.test_original_forward93 import CONTRACT, _bar, make_example


def synthetic_batch(n, calendar, price, *, maximum=100, volume=50):
    day,=calendar.sessions
    at=day.start+timedelta(minutes=n)
    value=D(price)
    bar=StrategyBar('jm',CONTRACT,'1m',at,day.trading_day,value,value+4,value-4,value,D(volume),None,
                    'isolated-minute:'+at.isoformat(),at,session_open_at=day.start,session_close_at=day.end)
    fees=FeeSchedule(D(0),D(1),D(0),D(2),D(0),D(3),'isolated-fees')
    terms=ExecutionFacts(CONTRACT,day.trading_day,D(1),D(60),D(1200),D('.1'),D('.1'),D(1400),D(1100),fees,
                         'isolated-terms')
    minute=ExecutionMinute(ExecutionBar(bar,terms),at,day.known_at,True,1,maximum)
    return MinuteBatch((minute,))


def isolated(day=date(2026,12,15), *, tamper=False):
    tape,cross,cal=make_example(day)
    at=routing.AT(cross['bar_end'])
    rows={f:list(r) for f,r in tape.rows.items()}
    # An independently completed management close reaches the previously calculated P6 stop.
    rows['15m'].append(_bar(at+timedelta(minutes=15),1295,1280,'-2',low=1290,high=1300))
    if tamper:
        rows['15m'][2] |= dict(action='OPEN_LONG',intent='untrusted',geometry='NEAR',direction='LONG')
    tape=forward.admission.TAPE(dict(product='jm',physical_contract=CONTRACT,
                                   frequencies={f:dict(bars=r) for f,r in rows.items()}))
    book=p9.Account('isolated-fixture-not-e8',ResearchPolicy(('jm','rb')),calendar=(cal,))
    route=routing._Route(book,{CONTRACT:tape},{(CONTRACT,'15m',at):cross['source']},forward.load_library())
    return route,cal,at


def test_autonomous_positive_reaches_native_order_then_fills_and_protects_on_strict_clocks():
    route,calendar,known_bar=isolated(tamper=True)
    book=route.book
    for i in range(1,45):
        route.advance(synthetic_batch(i,calendar,1278 if i<30 else 1270))
    found=route.advance(synthetic_batch(45,calendar,1258))
    assert found['result']=='RESEARCH_OPEN_QUEUED' and found['admission']['action']=='OPEN_SHORT'
    assert found['admission']['intent'] is None and not book.fills
    pending=book.pending_opens[CONTRACT]
    assert (pending.side,pending.quantity,pending.risk_stop,pending.confirmed_at)==('SHORT',4,D(1293),known_bar+routing.TICK)
    route.advance(synthetic_batch(46,calendar,1257))
    assert [(f.action,f.quantity,f.price) for f in book.fills]==[('OPEN',4,D(1256))]
    for n in range(47,60):
        route.advance(synthetic_batch(n,calendar,1278))
    assert not book.pending_exits
    route.advance(synthetic_batch(60,calendar,1295))
    assert book.pending_exits[CONTRACT].reasons==(p9.REASON,) and book.positions[CONTRACT].quantity==4
    route.advance(synthetic_batch(61,calendar,1295))
    assert [(f.action,f.quantity,f.price,f.fee) for f in book.fills]==[
        ('OPEN',4,D(1256),D(4)),('CLEAR',4,D(1296),D(12))]
    assert book.cash==1_000_000-40*4*60-16 and not book.positions and not book.pending_exits
    restored=routing.journal.restore(book.run_id,book.policy,map(routing.journal.record,book.tape),calendar=book.calendar)
    assert routing.journal.projection(restored)==routing.journal.projection(book)


def test_supplied_action_and_unsigned_geometry_never_create_an_order():
    route,calendar,_=isolated(date(2026,12,10),tamper=True)
    outcome=route.advance(synthetic_batch(45,calendar,1258))
    assert outcome['result']=='NO_ORIGINAL_ENTRY' and outcome['admission']['action']=='WAIT_EVIDENCE'
    assert not route.book.pending_opens and not route.book.order_events


def test_size_limit_blocks_genuine_autonomous_entry():
    route,calendar,_=isolated()
    got=route.advance(synthetic_batch(45,calendar,1258,maximum=3))
    assert got['admission']['action']=='OPEN_SHORT' and got['p6']['status']!='P6_RISK_ESTIMATED'
    assert not route.book.pending_opens and not route.book.order_events


def test_first_executable_minute_uses_its_own_volume_and_does_not_retry_open():
    route,calendar,_=isolated()
    got=route.advance(synthetic_batch(45,calendar,1258))
    assert got['result']=='RESEARCH_OPEN_QUEUED'
    route.advance(synthetic_batch(46,calendar,1257,volume=2))
    assert route.book.order_events[-1].reason=='INSUFFICIENT_VOLUME_FOR_OPEN'
    route.advance(synthetic_batch(47,calendar,1257))
    assert not route.book.pending_opens and not route.book.fills


def test_historical_shared_account_has_full_coverage_and_no_original_fills():
    report=routing.run()
    assert report['results']=={'NO_ORIGINAL_ENTRY':83} and report['commands']=={'MinuteBatch':1110}
    assert len(report['coverage']['2026-02-04'])==len(report['coverage']['2026-02-05'])==15
    assert all(v['cash']==v['settlement_equity']=='1000000' for v in report['days'].values())
    assert report['restart_equal'] and report['restart']['minute_count']==555 and report['independent_score'] is None
