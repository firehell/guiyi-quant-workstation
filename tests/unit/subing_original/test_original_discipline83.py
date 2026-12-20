from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace as Obj

import pytest

from scripts.research import subing_original_discipline83 as d


START = datetime.fromisoformat('2026-02-27T21:00:00+08:00')
DAY = date(2026,3,2)
TICK = d.TICK


def setup(closes, *, stop_minutes=60, halted=date(2026,2,27)):
    session = d.risk.SessionProof(DAY,START,START+timedelta(minutes=stop_minutes),
                                  START-TICK,'trusted-session')
    rows = [dict(bar_end=(START+timedelta(minutes=15*i)).isoformat(),
                 confirmed_at=(START+timedelta(minutes=15*i)+TICK).isoformat(),trading_day=str(DAY),
                 source=f'candle-{i}',phase='OWNED',quality='VERIFIED',completed=True,
                 close=str(close),low='100',high='104',ema='101',epoch='same') for i,close in enumerate(closes,1)]
    tape = d.opening.ENTRY.Tape(dict(product='jm',physical_contract='JM2605',
                                   frequencies={'15m':dict(bars=rows)}))
    last = rows[-1]
    cross = dict(last,product='jm',physical_contract='JM2605',frequency='15m',direction='LONG')
    state = d.risk.State('fixed-account','fixed-ledger',counters=(('jm',3),),halted_products=(('jm',halted),))
    now = datetime.fromisoformat(last['confirmed_at'])
    limit = d.risk.DayStartEquity('fixed-account',DAY,D(1000000),START,'same-ledger')
    frame = d.risk.Frame('fixed-account','fixed-ledger',now,DAY,(),(),(),D(0),D(1000000),D(1000000),limit,
                         rounds_complete=True)
    return tape,cross,(session,),state,frame


def review(example, **changes):
    return d.review_opening(*example,**dict(technical_action='OPEN_LONG',qualification_source='confirmed-other-gates',
                                           sized=True,**changes))


def test_strictly_outside_then_reentry_preserves_original_p17_and_recovers_previous_trade_day():
    x = setup((102,106,103))
    r = review(x)
    assert r['opening']['reason']==d.P17
    assert r['opening']['first_exit_at']==START+timedelta(minutes=30)
    assert r['verdict']=='P7_REVIEW_RECOVERY_OPPORTUNITY'
    assert r['p7']['candidate']['day']==DAY
    assert r['p7']['candidate']['completion']['session']['start']==START
    assert x[3].halted_products==(('jm',date(2026,2,27)),)


def test_exact_box_edge_does_not_pass_p17_or_grant_p7():
    r = review(setup((102,104,103)))
    assert r['opening']['reason']=='P18_UNPROVEN'
    assert r['verdict']=='WAIT_OPENING_RANGE' and r['p7']['candidate'] is None
    assert r['p7']['halt_day']==date(2026,2,27) and r['p7']['product']=='PRODUCT_PAUSED'


def test_natural_night_clock_cannot_clear_a_pause_on_the_same_trade_day():
    r = review(setup((102,106),halted=DAY))
    assert r['opening']['reason']==d.P17
    assert r['verdict']=='P7_SAME_TRADING_DAY' and r['p7']['candidate'] is None


def test_session_end_confirmation_or_pending_exit_prevents_recovery():
    x = setup((102,106),stop_minutes=30)
    assert review(x)['verdict']=='P7_PAUSE_CURRENT_COMPLETION_REQUIRED'
    x = setup((102,106))
    changed = (*x[:-1],replace(x[-1],pending_exits=(('close-order','JM2605'),)))
    assert review(changed)['verdict']=='OCCUPIED_OR_SAME_CLOCK'


def test_account_float_loss_gate_and_unreconciled_net_rounds_each_block_recovery():
    x = setup((102,106))
    floated = (*x[:-1],replace(x[-1],positions=(('SA2605','LONG',1),),
                              floating=D(-50000),equity=D(950000)))
    r = review(floated)
    assert r['verdict']=='ACCOUNT_CLEAR_REQUIRED' and r['p7']['candidate'] is None
    incomplete = (*x[:-1],replace(x[-1],rounds_complete=False))
    assert review(incomplete)['verdict']=='WAIT_ROUND_LOSS_BASIS'


def test_missing_technical_gate_or_future_vwap_cannot_clear_the_account():
    x = setup((102,106))
    assert d.review_opening(*x,technical_action='WAIT_EVIDENCE',sized=True)['verdict']=='TECHNICAL_NOT_QUALIFIED'
    at = datetime.fromisoformat(x[1]['bar_end'])
    future = dict(contract='JM2605',day=DAY,end=at,known_at=at+2*TICK,source='future',close=D(106))
    with pytest.raises(ValueError,match='VWAP_DECISION_IDENTITY'):
        review(x,vwap=future)


def test_vwap_never_uses_after_cutoff_minutes_and_missing_amount_is_not_price_evidence():
    _,cross,sessions,_,_ = setup((102,106))
    rows = []
    for i in range(1,31):
        at = START+timedelta(minutes=i)
        b = Obj(physical_contract='JM2605',trading_day=DAY,frequency='1m',observation_eligible=True,
                bar_end=at,confirmed_at=at,volume=D(2),open=D(101),low=D(100),high=D(105),close=D(102),
                source_identity=f'physical-{i}')
        rows.append(Obj(active_rank1=True,received_at=at,facts_known_at=at-TICK,
                        execution=Obj(bar=b,facts=Obj(multiplier=D(60)))))
    amounts = [D(102)*120]*30
    w = d.vwap_prefix(rows,amounts,sessions,cross,'trusted-turnover')
    assert w['value']==D(102) and w['previous']['known_at']<w['end']
    amounts[10] = None
    w = d.vwap_prefix(rows,amounts,sessions,cross,'trusted-turnover')
    assert w['value'] is None and w['missing_from']==START+timedelta(minutes=11)
    rows[-1].received_at += TICK
    with pytest.raises(ValueError,match='VWAP_PREFIX_CLOCK'):
        d.vwap_prefix(rows,amounts,sessions,cross,'trusted-turnover')
