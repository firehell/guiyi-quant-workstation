from dataclasses import replace
from datetime import timedelta

import pytest

from scripts.research import subing_original_roll98 as roll


@pytest.mark.parametrize('inherit,expected_minute,price',[(True,1,'1726.5'),(False,2,'1725.5')])
def test_authenticated_2023_old_leg_replay_never_uses_new_prices(inherit,expected_minute,price):
    result=roll.witness(inherit)
    f=result['fills'][-1]
    assert f['contract']=='JM2305' and f['quantity']==4 and f['action']=='CLEAR'
    assert f['fill_at'].minute==expected_minute and f['price']==roll.holding.D(price)
    assert result['rolls'][0]['status']==('SETTLED_AT_SWITCH' if inherit else 'WORKING_AT_SWITCH')


def test_missing_roll_minute_preserves_existing_clear_or_records_required_clear():
    with_exit=roll.witness(True,missing=True)
    without=roll.witness(False,missing=True)
    assert with_exit['block']['pending']['reasons']==('SCRIPTED_OLD_LEG_EXIT',)
    assert without['block']['pending'] is None
    assert with_exit['block']['required']==without['block']['required']=='CLEAR'
    assert len(with_exit['fills'])==len(without['fills'])==1


def setup_switch(*, changed=None, second_switch=False, before_switch=False):
    commands,proof,calendar=roll.witness_archive()
    minutes=[m for m in commands if isinstance(m,roll.MinuteBatch)]
    switch=next(i for i,m in enumerate(minutes) if len(m.rows)>1)
    next_batch=minutes[switch+1]
    following=minutes[switch+2]
    rank=proof.rank.copy()
    if changed:
        next_batch=changed(next_batch)
        minutes[switch+1]=next_batch
    if second_switch:
        new,old=minutes[switch].rows
        delta=timedelta(days=1)

        def next_day(row,c):
            bar,facts=row.execution.bar,row.execution.facts
            day=bar.trading_day+delta
            b=replace(bar,physical_contract=c,bar_end=bar.bar_end+delta,confirmed_at=bar.confirmed_at+delta,
                      trading_day=day,session_open_at=bar.session_open_at+delta,session_close_at=bar.session_close_at+delta)
            return replace(row,execution=replace(row.execution,bar=b,facts=replace(facts,physical_contract=c,trading_day=day)),
                           received_at=row.received_at+delta,facts_known_at=row.facts_known_at+delta)

        next_batch=roll.MinuteBatch((next_day(new,'JM2401'),next_day(old,'JM2305')))
        rank[next_batch.rows[0].execution.bar.trading_day]='JM2401'
        minutes=[*minutes[:switch+1],next_batch]

    class Engine(roll.RollRoute):
        def _manage(self, minute):
            if minute.execution.bar.physical_contract==self.outgoing:
                super()._manage(minute)

        def _evaluate(self,minute,changed):
            return None

    book=roll.OriginalAccount('isolated-roll98-test',roll.ResearchPolicy(('jm','rb')))
    book.calendar=calendar
    route=Engine(book,{c.contract:None for c in calendar},{},(),
                 authority=roll.Authority(minutes,rank,'isolated-proof'))
    i=0
    for cmd in commands:
        if isinstance(cmd,roll.MinuteBatch):
            if before_switch and i==switch:
                return route,cmd,next_batch
            route.advance(cmd)
            if i==switch:
                break
            i+=1
        elif isinstance(cmd,roll.SubmitOpenings):
            req,=cmd.requests
            book.apply(cmd)
            route.managers[req.contract].queue(roll.EntryIntent(req.decision_id,'jm',req.contract,req.side,req.confirmed_at,
                '15m',req.confirmed_at,book.day))
    return route,next_batch,following


def test_omitting_new_owner_cannot_fill_old_and_peer_only_off_clock_may_continue():
    route,first,_=setup_switch(before_switch=True)
    saved,= (cmd for cmd in roll.witness_commands() if isinstance(cmd,roll.SubmitExit))
    route.book.apply(saved)
    route._align('JM2305')
    new,old=first.rows
    time=new.received_at-timedelta(hours=1)
    bar=replace(new.execution.bar,product='rb',physical_contract='RB2305',bar_end=time,confirmed_at=time,
                session_open_at=time-timedelta(minutes=1),session_close_at=time+timedelta(minutes=1))
    facts=replace(new.execution.facts,physical_contract='RB2305')
    peer=replace(new,execution=replace(new.execution,bar=bar,facts=facts),received_at=time,
                 facts_known_at=time-timedelta(minutes=1))
    route.advance(roll.MinuteBatch((peer,)))
    assert 'JM2305' in route.book.pending_exits
    route.advance(first)
    assert route.rolls[0]['status']=='SETTLED_AT_SWITCH'

    route,next_batch,_=setup_switch()
    before=tuple(route.book.tape)
    with pytest.raises(ValueError,match='ROLL98_OUTGOING_PHYSICAL_MINUTE_UNPROVEN'):
        route.advance(roll.MinuteBatch((next_batch.rows[1],)))
    assert tuple(route.book.tape)==before and len(route.book.fills)==1
    assert route.blocked['pending']['reasons']==(roll.REASON,)


def test_second_roll_with_working_old_exit_stops_before_ledger_change():
    route,second,_=setup_switch(second_switch=True)
    before=tuple(route.book.tape)
    with pytest.raises(ValueError,match='ROLL98_SECOND_ROLL_WITH_OLD_LEG'):
        route.advance(second)
    assert tuple(route.book.tape)==before and route.blocked['contract']=='JM2305'


def test_verified_but_unexecutable_old_quote_keeps_same_obligation():
    def zero_volume(batch):
        active,old=batch.rows
        b=replace(old.execution.bar,volume=roll.holding.D(0))
        return roll.MinuteBatch((active,replace(old,execution=replace(old.execution,bar=b))))

    route,failed,following=setup_switch(changed=zero_volume)
    original=route.book.pending_exits['JM2305']
    route.advance(failed)
    assert route.book.pending_exits['JM2305']==original and len(route.book.fills)==1
    route.advance(following)
    done=route.book.fills[-1]
    assert done.contract=='JM2305' and done.decision_id==original.intent_id and done.fill_at==following.rows[0].received_at


def test_even_without_a_position_an_activity_minute_must_equal_the_frozen_authority():
    commands,proof,calendar=roll.witness_archive()
    first=commands[0].rows[0]
    book=roll.OriginalAccount('isolated-flat98',roll.ResearchPolicy(('jm','rb')))
    book.calendar=calendar
    engine=roll.RollRoute(book,{c.contract:None for c in calendar},{},(),authority=proof)
    bar=replace(first.execution.bar,source_identity='synthetic-false-source')
    forged=replace(first,execution=replace(first.execution,bar=bar))
    with pytest.raises(ValueError,match='ROLL98_ACTIVE_PHYSICAL_MINUTE_UNPROVEN'):
        engine.advance(roll.MinuteBatch((forged,)))
    assert not book.tape and not book.marks


def test_mixed_receipt_batch_is_rejected_before_entering_rollover():
    route,first,_=setup_switch(before_switch=True)
    row=first.rows[0]
    bar=replace(row.execution.bar,product='rb',physical_contract='RB2305')
    facts=replace(row.execution.facts,physical_contract='RB2305')
    late=replace(row,execution=replace(row.execution,bar=bar,facts=facts),received_at=row.received_at+timedelta(seconds=1))
    before=tuple(route.book.tape)
    with pytest.raises(ValueError,match='ROLL98_MIXED_RECEIPT_CLOCK'):
        route.advance(roll.MinuteBatch((*first.rows,late)))
    assert tuple(route.book.tape)==before and route.book.rank1['jm']=='JM2305'
    assert not route.book.pending_exits


def test_cannot_skip_first_scheduled_switch_minute_and_fill_later():
    route,first,later=setup_switch(before_switch=True)
    before=tuple(route.book.tape)
    with pytest.raises(ValueError,match='ROLL98_EXPECTED_JM_CLOCK_UNCONSUMED'):
        route.advance(later)
    assert tuple(route.book.tape)==before and len(route.book.fills)==1
    assert route.blocked['contract']=='JM2305' and route.blocked['at']==first.rows[0].received_at
