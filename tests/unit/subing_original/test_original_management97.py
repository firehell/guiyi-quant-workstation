"""Isolated extension of the batch 93 synthetic route test. No new market reads."""
from dataclasses import replace
from decimal import Decimal as D

import pytest
from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy

from scripts.research import subing_original_management97 as check
from tests.unit.subing_original import test_original_forward93 as signal
from tests.unit.subing_original import test_original_route93 as original

ONE = original.ONE


def long_clock(*, existing=False, p9=False, unready_upper=False):
    ex,old,start = original.fixture(signal.make_example()[2].sessions[0].trading_day)
    key = signal.CONTRACT
    data = old[key].item
    bars = {k:[r.copy() for r in v['bars'] if signal.forward._at(r['bar_end'])<=start+45*ONE]
            for k,v in data['frequencies'].items()}
    s, = ex.calendar[0].sessions
    ex.calendar = (replace(ex.calendar[0],sessions=(replace(s,end=start+240*ONE),)),)
    ex.settlement = {s.trading_day:D(1252)}

    def price(i):
        if i<=180:
            return 1258-max(0,(i-45)//15)*2
        return 1252 if not p9 else 1296

    for freq,width in (('15m',15),('30m',30),('60m',60),('1d',240)):
        for i in range(width,241,width):
            if i<=45:
                continue
            close=price(i)
            end=start+i*ONE
            ema=1276-i//15 if i<=180 else 1245
            dif='0' if freq=='30m' and (i>=210 if existing else i>=180) else '-2'
            high=close+3
            if existing and i==180 and freq=='30m':
                close,high=1254,1257
            bars[freq].append(signal._bar(end,close,ema,dif,low=close-3,high=high))

    minutes=[]
    for i in range(1,241):
        source=ex.minutes[min(i,90)-1]
        end=start+i*ONE
        close=source.execution.bar.close if i<=45 else D(price(i))
        if existing and i==180:
            close=D(1254)
        low,high,volume=close-4,close+4,D(50)
        if i==181 or existing and 181<=i<=210:
            low=high=close
        new=replace(source.execution.bar,open=close,close=close,low=low,high=high,volume=volume,
                    bar_end=end,confirmed_at=end,session_close_at=start+240*ONE,
                    source_identity=signal._source('extended-minute'+end.isoformat()))
        minutes.append(replace(source,execution=replace(source.execution,bar=new),received_at=end))
    # A common executable minute also supplies the actual mark for every manager endpoint.
    if existing:
        for freq in ('15m','60m'):
            target=next(r for r in bars[freq] if signal.forward._at(r['bar_end'])==start+180*ONE)
            target.update(close='1254',open='1254',low='1251',high='1257')
    if unready_upper:
        last_before_handover=next(r for r in bars['30m'] if signal.forward._at(r['bar_end'])==start+120*ONE)
        last_before_handover['factor_ready']=False
    ex.minutes=tuple(minutes)
    item = data | dict(frequencies={k:dict(bars=v) for k,v in bars.items()})
    t = type(old[key]).__new__(type(old[key]))
    t._index(item,check.single.chain.digest(item),{f:dict(owned_status='VERIFIED') for f in bars})
    return ex,{key:t},start


@pytest.mark.parametrize('existing,p9',[(False,False),(True,False),(False,True)])
def test_t5_then_reverse_pending_and_cold_restart(tmp_path,existing,p9):
    prepared = long_clock(existing=existing,p9=p9)
    execution,_,start = prepared
    key = signal.CONTRACT

    class Single(check.single.Replay):
        directory = tmp_path

    one = Single(prepared)
    tape = one.segments[key][0]
    at, = one.rows

    def factory():
        book = check.shared.p9.Account('isolated97',ResearchPolicy(('jm','rb')),calendar=execution.calendar)
        return check.shared._Route(book,{key:tape},{(key,'15m',at):one.rows[at]['source']},one.library)

    both = factory()
    def with_peer(minute):
        bar,facts=minute.execution.bar,minute.execution.facts
        peer=replace(minute,execution=replace(minute.execution,
            bar=replace(bar,product='rb',physical_contract='RB2705',source_identity='peer:'+bar.source_identity),
            facts=replace(facts,physical_contract='RB2705',source_id='peer:'+facts.source_id)))
        return MinuteBatch((minute,peer))

    batches = tuple(map(with_peer,execution.minutes))
    witnesses = {}
    for i,batch in enumerate(batches,1):
        one.through(i)
        both.advance(batch)
        check.compare_holding(one,both,key)
        if i in (135,180,181,211):
            witnesses[i] = one.checkpoint(),check.shared_checkpoint(both)
    orders = [(f.action,f.quantity,(f.fill_at-start)//ONE) for f in both.book.fills]
    assert orders[0]==('OPEN',4,46)
    assert [(cmd.approval.from_frequency,cmd.approval.to_frequency,cmd.approval.known_at) for cmd in
            both.book.handover_commands.values()]==[('15m','30m',start+135*ONE+signal.TICK)]
    assert [r['at'] for r in both.management if r['frequency']=='30m'][0]==start+180*ONE
    if existing:
        assert orders==[('OPEN',4,46),('CLEAR',4,211)]
        assert any(e.status=='SUPERSEDED' for e in both.book.order_events)
    else:
        assert orders==[('OPEN',4,46),('REDUCE',1,182),('CLEAR',3,211)]
    if p9:
        assert both.management[-1]['status']=='ACCOUNT_CLEAR'
    for cut,(single_witness,shared_witness) in witnesses.items():
        restored_one=Single.recover(prepared,single_witness).drive()
        restored_both=check.reconstruct_shared(factory,batches,shared_witness)
        for batch in batches[cut:]:
            restored_both.advance(batch)
        assert restored_one.checkpoint()==one.checkpoint()
        assert check.shared_checkpoint(restored_both)==check.shared_checkpoint(both)
    minute,peer=batches[0].rows
    peer_bar=replace(peer.execution.bar,volume=peer.execution.bar.volume+1,source_identity='changed-first-peer-minute')
    changed=(MinuteBatch((minute,replace(peer,execution=replace(peer.execution,bar=peer_bar)))), *batches[1:])
    with pytest.raises(ValueError,match='MANAGEMENT97_RESTORE_PREFIX'):
        check.reconstruct_shared(factory,changed,witnesses[211][1])


def test_incomplete_upper_factor_cannot_authorize_an_earlier_t5(tmp_path):
    prepared = long_clock(unready_upper=True)
    execution,_,_=prepared
    key=signal.CONTRACT

    class Single(check.single.Replay):
        directory=tmp_path

    one=Single(prepared)
    at,=one.rows
    book=check.shared.p9.Account('isolated97-unready-upper',ResearchPolicy(('jm','rb')),calendar=execution.calendar)
    both=check.shared._Route(book,{key:one.segments[key][0]},{(key,'15m',at):one.rows[at]['source']},one.library)
    for i,minute in enumerate(execution.minutes[:135],1):
        one.through(i)
        both.advance(MinuteBatch((minute,)))
        check.compare_holding(one,both,key)
    assert book.management_period(key).active_frequency=='15m' and not book.handover_commands


@pytest.mark.parametrize('existing', [False,True])
def test_frozen_stop_uses_completed_physical_close_with_no_indicators(tmp_path,existing):
    one,both,execution,row,start = prepared_unready_management(tmp_path,p9=True,existing=existing)
    key=signal.CONTRACT
    assert one.book.positions[key].quantity==(4 if existing else 3)
    if existing:
        assert one.book.pending_exits[key].action=='REDUCE'
    one.through(210)
    both.advance(MinuteBatch((execution.minutes[209],)))
    received=check.compare_holding(one,both,key)
    clear=one.book.pending_exits[key]
    assert clear.reasons==(check.shared.p9.REASON,) and clear.confirmed_at==start+210*ONE+signal.TICK
    assert clear.evidence_ids[-1]==row['source'] and clear.quantity==received['quantity']
    assert one.managed[-1]['status']=='ACCOUNT_CLEAR'
    assert len(one.book.fills)==(1 if existing else 2)
    one.through(211)
    both.advance(MinuteBatch((execution.minutes[210],)))
    assert check.compare_holding(one,both,key)['quantity']==0
    assert one.book.fills[-1].fill_at==start+211*ONE


@pytest.mark.parametrize('drift', [dict(close='1297'),dict(completed=False),dict(source=''),dict(known=True)])
def test_frozen_stop_rejects_incomplete_or_mismatched_price_fact(tmp_path,drift):
    one,both,execution,row,_ = prepared_unready_management(tmp_path,p9=True)
    if 'known' in drift:
        drift=dict(confirmed_at=row['bar_end'])
    row.update(drift)
    with pytest.raises(ValueError,match='P9_PHYSICAL_CLOSE'):
        one.through(210)
    with pytest.raises(ValueError,match='P9_PHYSICAL_CLOSE'):
        both.advance(MinuteBatch((execution.minutes[209],)))
    assert not one.book.pending_exits and not both.book.pending_exits


def test_unready_factors_without_frozen_stop_still_block_discretionary_management(tmp_path):
    one,both,execution,_,_ = prepared_unready_management(tmp_path,p9=False)
    with pytest.raises(ValueError,match='MANAGEMENT_PREFIX'):
        one.through(210)
    with pytest.raises(ValueError,match='MANAGEMENT_PREFIX'):
        both.advance(MinuteBatch((execution.minutes[209],)))
    assert not one.book.pending_exits and not both.book.pending_exits


def prepared_unready_management(tmp_path, *, p9, existing=False):
    prepared=long_clock(p9=p9,existing=existing)
    execution,_,start=prepared
    key=signal.CONTRACT

    class Single(check.single.Replay):
        directory=tmp_path

    one=Single(prepared)
    at,=one.rows
    tape=one.segments[key][0]
    book=check.shared.p9.Account('isolated97-unready-current',ResearchPolicy(('jm','rb')),calendar=execution.calendar)
    both=check.shared._Route(book,{key:tape},{(key,'15m',at):one.rows[at]['source']},one.library)
    for i,minute in enumerate(execution.minutes[:209],1):
        one.through(i)
        both.advance(MinuteBatch((minute,)))
    check.compare_holding(one,both,key)
    row=next(r for r in tape.rows['30m'] if signal.forward._at(r['bar_end'])==start+210*ONE)
    row.update(factor_ready=False,ema=None,dif=None,dea=None)
    return one,both,execution,row,start
