"""Opt-in shared old-leg liquidation with an authenticated offline minute tape."""
from collections import defaultdict
from dataclasses import asdict
import gzip
from hashlib import sha256
import json

from guiyi_quant.subing_original.account import MinuteBatch, OriginalAccount, ResearchPolicy, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original.exits import ExitObligation
from guiyi_quant.subing_original_discipline import SessionProof
from guiyi_quant.subing_original_risk23 import InstrumentDay
from scripts.research import subing_original_account_journal as archive
from scripts.research import subing_original_holding98 as holding

shared, ROOT = holding.shared, holding.ROOT
OUTPUT = ROOT/'output/subing-original-98/roll'
POLICY = 'subing_original98_shared_physical_old_leg_v1'
REASON = 'RANK1_CHANGED_CLOSE_OLD'
WITNESS = 'original-witness-roll-2023-04-14-authority-input'
PINS = {'prefix':'cb81b808e9e8bf246a6ded1ac8c04bc5c4c81d00f89fe00aada6dccca0b3b114',
        'suffix':'dfc4e0bb091d4c5b6d4516b8f6d16596f07f9e17a0b65b114f4ae6e23e682ecb'}


def require(ok, reason):
    if not ok:
        raise ValueError('ROLL98_'+reason)


class Authority:
    """Use verified physical rows, including the old non-rank1 leg, without quote substitution."""

    def __init__(self, batches, rank, source):
        require(source and rank,'AUTHORITY_IDENTITY')
        self.source,self.rank,self.rows,self.active = source,dict(rank),{},{}
        for batch in batches:
            for row in batch.rows:
                bar = row.execution.bar
                if bar.product!='jm':
                    continue
                key = (bar.bar_end,bar.physical_contract)
                require(key not in self.rows and bar.trading_day in self.rank and
                        row.active_rank1==(self.rank[bar.trading_day]==bar.physical_contract), 'AUTHORITY_ROW')
                self.rows[key]=row
                if row.active_rank1:
                    require(bar.bar_end not in self.active,'ACTIVE_AUTHORITY_DUPLICATE')
                    self.active[bar.bar_end]=row
        self.clocks=tuple(sorted(self.active))
        require(self.clocks,'ACTIVE_AUTHORITY_EMPTY')

    def proves(self, row, clock, day, *, executable=False):
        bar,facts = row.execution.bar,row.execution.facts
        return (self.rows.get((clock,bar.physical_contract))==row and bar.product=='jm' and
            bar.frequency=='1m' and bar.bar_end==bar.confirmed_at==row.received_at==clock and
            bar.observation_eligible and row.facts_known_at<clock and
            facts.physical_contract==bar.physical_contract and facts.trading_day==bar.trading_day==day and
            all((bar.source_identity,facts.source_id,facts.fees.source_id)) and
            (not executable or row.minimum_order is not None and row.maximum_order is not None))


class RollRoute(shared._Route):
    """Existing admission and risk checks, plus an opt-in old-leg liquidation obligation."""

    def __init__(self,book,tapes,bases,library,*,authority):
        super().__init__(book,tapes,bases,library)
        require(isinstance(authority,Authority) and not book.tape and book.run_id!=shared.RUN,'FRESH_AUTHORIZED_ROUTE')
        self.authority=authority
        self.outgoing=None
        self.blocked=None
        self.rolls=[]
        self.jm_offset=0

    def _block(self, clock, old, reason):
        pos=self.book.positions[old]
        existing=self.book.pending_exits.get(old)
        self.blocked=dict(at=clock,contract=old,quantity=pos.quantity,position=pos.position_id,
            required='CLEAR',pending=asdict(existing) if existing else None,authority=self.authority.source)
        raise ValueError('ROLL98_'+reason)

    def advance(self,batch):
        require(self.blocked is None,'BLOCKED_REQUIRES_PREFIX_REPLAY')
        require(batch.rows,'MINUTE_BATCH')
        clock=batch.rows[0].received_at
        require(all(row.received_at==clock for row in batch.rows),'MIXED_RECEIPT_CLOCK')
        jm=[row for row in batch.rows if row.execution.bar.product=='jm']
        active=[row for row in jm if row.active_rank1]
        require(len(active)<=1,'ACTIVE_OWNER')
        previous=self.book.rank1.get('jm')
        held=self.book.positions.get(previous)
        clocks=self.authority.clocks
        next_clock=clocks[self.jm_offset] if self.jm_offset<len(clocks) else None
        if next_clock is not None and clock>next_clock:
            if self.outgoing in self.book.positions:
                self._block(next_clock,self.outgoing,'EXPECTED_JM_CLOCK_UNCONSUMED')
            if held and self.authority.active[next_clock].execution.bar.physical_contract!=previous:
                self._block(next_clock,previous,'EXPECTED_JM_CLOCK_UNCONSUMED')
            require(False,'EXPECTED_JM_CLOCK_UNCONSUMED')
        expected=self.authority.active[next_clock] if clock==next_clock else None
        current=(expected or (active[0] if active else None))
        prior_quantity=held.quantity if held else 0
        prior_order=self.book.pending_exits.get(previous)
        fill_offset=len(self.book.fills)
        if (self.outgoing in self.book.positions and current and
                current.execution.bar.physical_contract!=previous):
            self._block(clock,self.outgoing,'SECOND_ROLL_WITH_OLD_LEG')
        old=previous if current and previous in self.book.positions and current.execution.bar.physical_contract!=previous else self.outgoing
        if old in self.book.positions:
            quotes=[row for row in batch.rows if not row.active_rank1 and row.execution.bar.physical_contract==old]
            if current or jm:
                day=current.execution.bar.trading_day if current else None
                if (not active or active[0]!=expected or len(quotes)!=1 or
                        not self.authority.proves(active[0],clock,day) or
                        not self.authority.proves(quotes[0],clock,day,executable=True)):
                    self._block(clock,old,'OUTGOING_PHYSICAL_MINUTE_UNPROVEN')
        require(expected is None if not active else active[0]==expected and
                self.authority.proves(active[0],clock,active[0].execution.bar.trading_day),'ACTIVE_PHYSICAL_MINUTE_UNPROVEN')
        require(all(self.authority.proves(row,clock,row.execution.bar.trading_day) for row in jm if not row.active_rank1),
                'NON_RANK1_PHYSICAL_MINUTE_UNPROVEN')
        result=super().advance(batch)
        if expected is not None:
            self.jm_offset+=1
        new=self.book.rank1.get('jm')
        if prior_quantity and previous!=new and previous not in self.book.positions:
            fills=[f for f in self.book.fills[fill_offset:] if f.contract==previous]
            require(prior_order is not None and prior_order.action=='CLEAR' and sum(f.quantity for f in fills)==prior_quantity
                    and all(f.action=='CLEAR' and f.decision_id==prior_order.intent_id and f.fill_at==clock for f in fills),
                    'AT_SWITCH_OLD_CLEAR_RECEIPT')
            self.rolls.append(dict(at=clock,old=previous,new=new,quantity=prior_quantity,inherited=True,
                                   status='SETTLED_AT_SWITCH',order=asdict(prior_order),fills=[asdict(f) for f in fills]))
        if self.outgoing is not None:
            if self.outgoing not in self.book.positions:
                self.outgoing=None
            else:
                require({k for k,p in self.book.positions.items() if p.product=='jm'}=={self.outgoing} and
                        not any(r.product=='jm' for r in self.book.pending_opens.values()),'OUTGOING_OCCUPANCY')
        return result

    def _rollover(self,prior_rank,batch):
        book=self.book
        current=book.rank1.get('jm')
        if prior_rank not in book.positions or current==prior_rank:
            return
        require(self.outgoing is None,'SECOND_ROLL_WITH_OLD_LEG')
        new,=(row for row in batch.rows if row.active_rank1 and row.execution.bar.physical_contract==current)
        old,=(row for row in batch.rows if not row.active_rank1 and row.execution.bar.physical_contract==prior_rank)
        at=new.execution.bar.bar_end
        pos=book.positions[prior_rank]
        obligation=book.pending_exits.get(prior_rank)
        inherited=bool(obligation and obligation.action=='CLEAR')
        if not inherited:
            obligation=ExitObligation(f'{pos.position_id}:roll:{at.isoformat()}',pos.position_id,prior_rank,
                'CLEAR',pos.quantity,pos.quantity,at+shared.TICK,(REASON,),(new.execution.bar.source_identity,))
            book.apply(SubmitExit(obligation))
        require(book.pending_exits.get(prior_rank)==obligation and obligation.remaining==pos.quantity,
                'OLD_EXIT_RECEIPT')
        self.outgoing=prior_rank
        self.rolls.append(dict(at=at,old=prior_rank,new=current,quantity=pos.quantity,
            old_source=old.execution.bar.source_identity,new_source=new.execution.bar.source_identity,
            inherited=inherited,status='WORKING_AT_SWITCH',order=asdict(obligation)))

    def _manage(self, minute):
        key=minute.execution.bar.physical_contract
        if key==self.outgoing:
            order=self.book.pending_exits.get(key)
            require(not minute.active_rank1 and order is not None and order.action=='CLEAR' and
                    self.managers[key].pending==order,'OLD_LEG_EXIT_ONLY')
            return
        return super()._manage(minute)


def witness_commands():
    directory = ROOT/'output/subing-original-account/version3'
    previous=None
    sequence=0
    commands=[]
    for part,pin in PINS.items():
        path=directory/f'{WITNESS}.{part}.jsonl.gz'
        raw=path.read_bytes()
        require(sha256(raw).hexdigest()==pin,'WITNESS_SHA')
        for line in gzip.decompress(raw).splitlines():
            row=json.loads(line)
            checksum=row.pop('hash')
            sequence+=1
            require(row['run_id']==WITNESS and row['sequence']==sequence and
                    (previous is None or row['previous']==previous) and archive.digest(row)==checksum,'WITNESS_CHAIN')
            previous=checksum
            commands.append(archive._command(row['command']))
    return commands


def witness_archive():
    commands=witness_commands()
    batches=tuple(c for c in commands if isinstance(c,MinuteBatch))
    rank={r.execution.bar.trading_day:r.execution.bar.physical_contract for b in batches for r in b.rows if r.active_rank1}
    require({str(k):v for k,v in rank.items()}=={'2023-04-13':'JM2305','2023-04-14':'JM2309'},'WITNESS_SCOPE')
    groups=defaultdict(list)
    for batch in batches:
        for row in batch.rows:
            b=row.execution.bar
            groups[b.physical_contract,b.trading_day,b.session_open_at].append(row)
    days=defaultdict(list)
    for (contract,day,start),rows in groups.items():
        facts=rows[0]
        end=rows[-1].received_at
        days[contract,day].append(SessionProof(day,start,end,facts.facts_known_at,facts.execution.bar.source_identity))
    calendar=tuple(InstrumentDay(k[0],tuple(v)) for k,v in days.items())
    return commands,Authority(batches,rank,holding.single.chain.digest(PINS)),calendar


def witness(inherit, *, missing=False):
    commands,authority,calendar=witness_archive()

    class ExecutionOnly(RollRoute):
        def _manage(self,minute):
            if minute.execution.bar.physical_contract==self.outgoing:
                super()._manage(minute)

        def _evaluate(self,minute,changed):
            return None

    run_id=f'{POLICY}:{authority.source}:{"inherited" if inherit else "issued"}:{"missing" if missing else "covered"}'
    book=OriginalAccount(run_id,ResearchPolicy(('jm',)))
    book.calendar=calendar
    route=ExecutionOnly(book,{c.contract:None for c in calendar},{},(),authority=authority)
    for event in commands:
        if isinstance(event,MinuteBatch):
            observed=MinuteBatch(tuple(row for row in event.rows if row.active_rank1)) if missing else event
            try:
                route.advance(observed)
            except ValueError as err:
                require(missing and str(err)=='ROLL98_OUTGOING_PHYSICAL_MINUTE_UNPROVEN','WITNESS_FAILURE')
                break
        elif isinstance(event,SubmitOpenings):
            request,=event.requests
            book.apply(event)
            require(book.pending_opens.get(request.contract)==request,'WITNESS_OPEN')
            route.managers[request.contract].queue(EntryIntent(request.decision_id,request.product,request.contract,
                request.side,request.confirmed_at,'15m',request.confirmed_at,book.day))
        elif inherit:
            book.apply(event)
            route._align(event.obligation.contract)
    fills=[asdict(f) for f in book.fills]
    require(fills and fills[0]['action']=='OPEN' and fills[0]['contract']=='JM2305','WITNESS_RECEIPT')
    if missing:
        require(route.blocked and len(fills)==1 and 'JM2305' in book.positions and not route.rolls,'MISSING_FAIL_CLOSED')
    else:
        require(len(fills)>=2 and fills[-1]['action']=='CLEAR' and all(f['contract']=='JM2305' for f in fills)
                and not book.positions and not book.pending_exits,'OLD_PHYSICAL_CLOSED')
    return dict(policy=POLICY,run_id=run_id,authority=authority.source,inherit=inherit,missing=missing,rolls=route.rolls,
                block=route.blocked,fills=fills,cash=book.cash,events=[asdict(x) for x in book.order_events])


if __name__=='__main__':
    print(holding.single.chain.store(OUTPUT,dict(policy=POLICY,inputs=PINS,
        runs=[witness(True),witness(False),witness(True,missing=True),witness(False,missing=True)])))
