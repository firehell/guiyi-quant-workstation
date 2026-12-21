from dataclasses import asdict, replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

import pytest
from app.market_data.aggregation import SessionWindow
from guiyi_quant.paper import FeeSchedule
from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
from guiyi_quant.subing_original.account import ExecutionMinute, MinuteBatch

from scripts.research import subing_original_shared99 as shared

MINUTE = timedelta(minutes=1)
START = datetime(2024,1,2,1,0,tzinfo=timezone.utc)
SESSIONS = (SessionWindow(START,START+2*MINUTE),)


def row(i, *, product='jm', contract='JM2405', rank=True, n=0):
    at = START+i*MINUTE
    day = at.date()
    bar = StrategyBar(product,contract,'1m',at,day,D(1500+n),D(1503+n),D(1497+n),D(1501+n),D(100),None,
                      f'{contract}:{i}',at,session_open_at=START,session_close_at=SESSIONS[0].end)
    fees = FeeSchedule(D(0),D(1),D(0),D(1),D(0),D(1),'fee')
    facts = ExecutionFacts(contract,day,D(1),D(60),D(1500),D('.1'),D('.1'),D(1600),D(1400),fees,'terms')
    return ExecutionMinute(ExecutionBar(bar,facts),at,START,rank,1,100)


def covered():
    rows = {('rb','RB2405',True):tuple(row(i,product='rb',contract='RB2405') for i in (1,2)),
            ('jm','JM2401',False):tuple(row(i,contract='JM2401',rank=False) for i in (1,2)),
            ('jm','JM2405',True):tuple(row(i) for i in (1,2))}
    return dict.fromkeys(rows,SESSIONS),rows


def test_two_products_and_the_real_old_leg_share_exactly_one_batch_each_minute():
    schedule,rows = covered()
    out = list(shared.complete_batches(schedule,rows,START.date()))
    assert len(out)==2
    assert all([shared.leg(m) for m in batch.rows]==[('jm','JM2405',True),('jm','JM2401',False),
                                                     ('rb','RB2405',True)] for batch in out)


@pytest.mark.parametrize('fault',('missing_old','missing_terminal','asynchronous','duplicate'))
def test_missing_old_or_minute_and_asynchronous_receipt_do_not_form_native_batches(fault):
    schedule,rows = covered()
    old = ('jm','JM2401',False)
    primary = ('jm','JM2405',True)
    if fault=='missing_old':
        rows.pop(old)
    elif fault=='missing_terminal':
        rows={k:v[:1] for k,v in rows.items()}
    elif fault=='asynchronous':
        first,second=rows[old]
        rows[old]=(replace(first,received_at=first.received_at+timedelta(seconds=1)),second)
    else:
        rows[primary]=(rows[primary][0],*rows[primary])
    with pytest.raises(ValueError,match='SHARED99_'):
        list(shared.complete_batches(schedule,rows,START.date()))


def cohort(row_, *, freq='15m', action='WAIT_EVIDENCE'):
    b = row_.execution.bar
    fields = dict(at=b.bar_end.isoformat(),confirmed_at=(b.bar_end+shared.TICK).isoformat(),
                  product=b.product,contract=b.physical_contract,day=str(b.trading_day))
    return fields | dict(qualified=[],manager=None,signals=[fields | dict(action=action,source='factor',
        frequency=freq,close=str(b.close),intent=None)])


def test_strict_technical_cohorts_dispatch_after_native_mark_in_registered_order():
    schedule,rows = covered()
    batches = list(shared.complete_batches(schedule,rows,START.date()))
    jm,_,rb = batches[0].rows
    records = {jm.received_at:[cohort(rb),cohort(jm)]}
    frames = list(shared.select_signals(batches,records,START.date()))
    assert [r['product'] for r in frames[0][2]]==['jm','rb'] and not frames[1][2]
    for events in ({jm.received_at:[cohort(jm,action='OPEN_LONG')]},
                   {START:[cohort(jm)]},
                   {jm.received_at:[cohort(jm) | dict(contract='JM2401')]}):
        with pytest.raises(ValueError,match='SHARED99_'):
            list(shared.select_signals(batches,events,START.date()))


def test_checkpoint_binds_native_values_and_continues_the_same_iterator():
    first,second = row(1),row(2)
    day = START.date()
    frame1 = [(first.received_at,MinuteBatch((first,)),())]
    frame2 = [(second.received_at,MinuteBatch((second,)),())]
    baseline = shared.Prefix('fixed')
    baseline.consume(day,frame1)
    marker = asdict(baseline)
    baseline.consume(day,frame2)
    iterator = iter([(day,frame1),(day,frame2)])
    recovered = shared.recover('fixed',iterator,marker)
    for d,frames in iterator:
        recovered.consume(d,frames)
    assert asdict(baseline)==asdict(recovered)
    changed = row(1,n=1)
    with pytest.raises(ValueError,match='CHECKPOINT_PREFIX'):
        shared.recover('fixed',iter([(day,[(changed.received_at,MinuteBatch((changed,)),())])]),marker)
    altered_terms = replace(first.execution.facts,limit_up=D(1601))
    altered = replace(first,execution=replace(first.execution,facts=altered_terms))
    with pytest.raises(ValueError,match='CHECKPOINT_PREFIX'):
        shared.recover('fixed',iter([(day,[(altered.received_at,MinuteBatch((altered,)),())])]),marker)


def test_execution_input_refuses_even_when_market_rows_remain_available():
    window = shared.Window.__new__(shared.Window)
    window.gaps = [dict(reason='OLD_LEG_MINUTES_UNPROVEN'),dict(reason='ORDER_BOUNDS_UNPROVEN')]
    with pytest.raises(ValueError,match='EXECUTION_INPUTS_INCOMPLETE'):
        window.execution_stream()


def test_bad_day_does_not_advance_an_existing_checkpoint():
    first,second = row(1),row(2)
    day=START.date()
    cursor=shared.Prefix('fixed')
    cursor.consume(day,[(first.received_at,MinuteBatch((first,)),())])
    marker=asdict(cursor)
    with pytest.raises(ValueError,match='CHRONOLOGY'):
        cursor.consume(day,[(second.received_at,MinuteBatch((second,)),()),(first.received_at,MinuteBatch((first,)),())])
    assert asdict(cursor)==marker
