"""Audit every frozen 84 opening in both conditional holding routes."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256
from itertools import groupby, zip_longest

from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_original_management97 as previous

holding, shared, single = previous.holding, previous.shared, previous.single
transfer = holding.transfer
AT, ROOT = holding.AT, holding.ROOT
OUTPUT = ROOT/'output/subing-original-98/holding'
PLAN = '02d6072320c4c9ebab974ddb69cb47585dbc840d5a51420315dbf31c29c6c015'


def require(ok, reason):
    if not ok:
        raise ValueError('HOLDING98_'+reason)


class Market:
    def __init__(self, execution, parts):
        self.execution,self.parts = execution,parts
        self.tapes = {k:shared.admission.TAPE(p.item) for k,p in parts.items()}
        self.batches = tuple(tuple(rows) for _,rows in groupby(execution.minutes,key=lambda m:m.received_at))
        self.clocks = tuple(rows[0].received_at for rows in self.batches)
        require(self.clocks==tuple(sorted(set(self.clocks))),'MARKET_CLOCKS')
        self.active = {}
        self.minutes = {}
        for clock,batch in zip(self.clocks,self.batches,strict=True):
            active, = (m for m in batch if m.active_rank1)
            bar = active.execution.bar
            require(execution.rank1_by_day[bar.trading_day]==bar.physical_contract and bar.bar_end==clock,'ACTIVE_OWNER')
            self.active[clock] = active
            for minute in batch:
                key = minute.execution.bar.physical_contract,clock
                require(key not in self.minutes,'PHYSICAL_MINUTE_DUPLICATE')
                self.minutes[key] = minute

    def window(self, first, last):
        lo,hi = bisect_left(self.clocks,first),bisect_right(self.clocks,last)
        require(0<=lo<hi and self.clocks[lo]==first and self.clocks[hi-1]==last,'CASE_SCOPE')
        return self.batches[lo:hi]


def command_index(report):
    basis,entry = {},{}
    for item in report['ledger_commands']:
        offset,command = item['after'],item['command']
        if command['kind']=='Basis':
            raw = command['value']
            key=(offset,raw['contract'],raw['source_identity'])
            require(key not in basis,'DUPLICATE_BASIS')
            basis[key]=shared.journal._command(command)
        elif command['kind']=='SubmitOpenings':
            typed=shared.journal._command(command)
            for request in typed.requests:
                require(request.decision_id not in entry and len(typed.requests)==1,'OPENING_COMMAND_SCOPE')
                entry[request.decision_id]=(basis[offset,request.contract,request.evidence_id],typed)
    return entry


def fill_values(book, *, wire=False):
    return tuple(transfer.fill_facts(single.chain.wire(asdict(x)) if wire else asdict(x)) for x in book.fills)


def comparable(book, contract):
    position = book.positions.get(contract)
    opening = book.pending_opens.get(contract)
    exit_ = book.pending_exits.get(contract)
    obligation = asdict(exit_) if exit_ else None
    if obligation:
        proofs = []
        for source in exit_.evidence_ids:
            fill = next((f for f in book.fills if source==f.fill_id or source.startswith(f.fill_id+':')),None)
            require(fill is not None or not source.startswith(book.run_id+':fill:'),'UNBOUND_FILL_EVIDENCE')
            proofs.append(source if fill is None else ('RECEIPT',transfer.fill_facts(asdict(fill)),source[len(fill.fill_id):]))
        obligation['evidence_ids'] = tuple(proofs)
    return dict(cash=book.cash, fills=fill_values(book),
                position=None if position is None else asdict(position),
                pending_open=asdict(opening) if opening else None,pending_exit=obligation,
                period=asdict(book.management_period(contract)) if position else None,
                rank=book.rank1.get('jm'),day_start=book.day_start,day_halted=book.day_halted)


def difference(left, right):
    for index,(a,b) in enumerate(zip_longest(left,right)):
        if a!=b:
            return dict(index=index,single=a,shared=b)
    return None


def failure(lane, tick, reason, verified):
    return dict(lane=lane,at=tick,reason=reason,verified_clocks=verified)


def try_lane(lane, tick, verified, advance):
    try:
        advance()
    except ValueError as error:
        return failure(lane,tick,str(error),verified)
    return None


def apply_open(lane, basis, order, day):
    request, = order.requests
    lane.book.apply(basis)
    lane.book.apply(order)
    require(lane.book.pending_opens.get(request.contract)==request,'GIVEN_NOT_QUEUED')
    lane.managers[request.contract].queue(EntryIntent(request.decision_id,'jm',request.contract,request.side,
        request.confirmed_at,'15m',basis.bar_end,day))


def settle(execution, book, active):
    bar = active.execution.bar
    if bar.bar_end!=bar.session_close_at:
        return None
    mark = execution.settlement[bar.trading_day]
    position = book.positions.get(bar.physical_contract)
    value = D(0) if position is None else sum((1 if position.side=='LONG' else -1) * (mark-lot.price) *
        lot.quantity * active.execution.facts.multiplier for lot in position.lots)
    return dict(day=bar.trading_day,at=bar.bar_end,settlement=mark,cash=book.cash,equity=book.cash+value,
                open_quantity=position.quantity if position else 0,close_equity=book.equity())


def build_lanes(market, batches, request, ticks):
    contract=request.contract
    contracts = {row.execution.bar.physical_contract for batch in batches for row in batch}
    dates = {row.execution.bar.trading_day for batch in batches for row in batch}
    calendar = tuple(day for day in market.execution.calendar if day.contract in contracts and day.sessions[0].trading_day in dates)
    sessions = {k:tuple(s for c in calendar if c.contract==k for s in c.sessions) for k in sorted(contracts)}
    identity=single.chain.digest((PLAN,ticks,contract,request.confirmed_at,request.decision_id,request.side))
    a = shared.p9.Account(f'given-single98:{identity}',ResearchPolicy(('jm',),slippage_ticks=ticks),calendar=calendar)
    b = shared.p9.Account(f'given-shared98:{identity}',ResearchPolicy(('jm','rb'),slippage_ticks=ticks),calendar=calendar)
    one = previous.GivenSingle(a,market.parts[contract],market.execution.settlement,sessions[contract])
    for key in contracts-{contract}:
        one.managers[key] = holding.ManagementReplay('jm',key,sessions[key],require_p9_handover=True)
        one.segments[key] = market.tapes[key],market.parts[key]
    many = previous.GivenShared(b,{k:market.tapes[k] for k in sorted(contracts)},{},())
    return one,many


def normalized_archive(row, side):
    if side!='LONG' or row['frequency'] not in ('30m','60m') or tuple(row['reasons'])!=(holding.LEGACY,):
        return row
    return row | dict(reasons=[holding.b17.DEATH_REDUCE])


def replay_round(market,path,basis,order,ticks,archived_rows):
    at,contract = AT(path.signal_at),path.contract
    end = AT(path.closed['exit']) if path.closed else market.clocks[-1]
    request, = order.requests
    require((basis.contract,basis.frequency,basis.bar_end,request.decision_id)==(contract,'15m',at,path.position)
            and request.confirmed_at==at+shared.TICK,'GIVEN_ENTRY_IDENTITY')
    batches = market.window(at,end)
    first_bar = market.active[at].execution.bar
    one,many = build_lanes(market,batches,request,ticks)
    timelines = {'single':one,'shared':many}
    stopped,first_gap,verified,days = {},None,0,[]
    for i,batch in enumerate(batches):
        clock = batch[0].received_at
        for name,lane in timelines.items():
            if name in stopped:
                continue

            def advance():
                lane.advance(batch if name=='single' else MinuteBatch(batch))
                if i==0:
                    apply_open(lane,basis,order,first_bar.trading_day)

            if issue:=try_lane(name,clock,verified,advance):
                stopped[name]=issue
        if not stopped and first_gap is None:
            a,b = comparable(one.book,contract),comparable(many.book,contract)
            rows = difference(one.managed,many.management)
            events = {name:tuple((x.at,x.status,x.reason) for x in lane.book.order_events) for name,lane in timelines.items()}
            marks = {name:settle(market.execution,lane.book,market.active[clock]) for name,lane in timelines.items()}
            if a!=b or rows or events['single']!=events['shared'] or marks['single']!=marks['shared']:
                first_gap = dict(at=clock,state=difference(a.items(),b.items()),management=rows,
                  order_event=difference(events['single'],events['shared']),settlement=difference(marks['single'] or (),marks['shared'] or ()))
            else:
                verified += 1
                if marks['single']:
                    require(one.daily[-1]==marks['single'],'DAILY_SETTLEMENT')
                    days.append(marks['single'])
    actual = {name:fill_values(lane.book,wire=True) for name,lane in timelines.items()}
    recorded = tuple(transfer.fill_facts(f) for f in (path.opening,*path.exits))
    original = [normalized_archive(row,path.side) for row in archived_rows]
    original_diff = difference(original,previous.single.chain.wire(one.managed))
    return dict(contract=contract,side=path.side,signal=at,end=end,active_clocks=len(batches),
        books={k:lane.book.run_id for k,lane in timelines.items()},entry_receipt_owner=path.position,
        cross_day=path.opening['trading_day']!=str(market.active[end].execution.bar.trading_day),
        archived_closed=path.closed is not None,turns=one.switches,
        verified_clocks=verified,stopped=stopped,first_path_gap=first_gap,settlements=days,
        prefix_management=len(one.managed),b17=len(one.b17_reclassifications),
        recorded_legs=recorded,replayed_legs=actual,archive_legs_gap={k:difference(recorded,v) for k,v in actual.items()},
        archive_management_gap=original_diff,
        ending={k:comparable(lane.book,contract) for k,lane in timelines.items()})


def report_account(market, ticks):
    archived = holding.replay
    pin = archived.PINS[archived.chain.PROBE,ticks]
    report,ledger,orders,paths,_ = transfer.read_book(archived.OUTPUT/'accounts',pin)
    require(report['terms']==market.execution.sources['snapshot'] and report['protocol']==archived.PLAN and
            report['slippage_ticks']==ticks and report['management_policy']==holding.previous.POLICY,'SOURCE84')
    paired_commands = command_index(report)
    all_orders = {o['intent_id']:o for group in orders.values() for o in group}
    management = defaultdict(list)
    for row in report['management']:
        management[row['contract']].append(row)
    cases = []
    for key,path in sorted(paths.items(),key=lambda pair:pair[0][2]):
        transfer.proof.audit_receipts(path,all_orders,ledger,market.minutes,report)
        end = AT(path.closed['exit']) if path.closed else market.clocks[-1]
        rows = [r for r in management[key[0]] if path.entered<=AT(r['at'])<=end and path.quantity(AT(r['at']))]
        cases.append(replay_round(market,path,*paired_commands[path.position],ticks,rows))
    totals = Counter()
    for r in cases:
        totals.update(['rounds','closed' if r['archived_closed'] else 'open_at_window_end'])
        totals['frozen_fills']+=len(r['recorded_legs'])
        totals['cross_day']+=r['cross_day']
        totals['case_windows_reaching_roll']+=bool(r['turns'])
        totals['held_rounds_after_roll_batch']+=any(x['remaining']>0 for x in r['turns'])
        totals['roll_batch_old_closes']+=sum(any(f[0]==x['at'].isoformat() and f[1]==x['previous'] and
                                               f[3]=='CLEAR' for f in r['recorded_legs']) for x in r['turns'])
        totals['clock_pairs']+=r['verified_clocks']
        totals['active_clocks']+=r['active_clocks']
        totals['fully_compared']+=not r['stopped'] and not r['first_path_gap']
        totals['original_receipts_equal']+=not r['stopped'] and not any(r['archive_legs_gap'].values())
        for name in r['stopped']:
            totals[f'{name}_stopped']+=1
    require(totals['rounds']==len(paths)==sum(f['action']=='OPEN' for f in report['fills']) and
            totals['frozen_fills']==len(report['fills']) and
            len({run for row in cases for run in row['books'].values()})==2*len(cases),'ORIGINAL_DENOMINATOR')
    return dict(account=pin,totals=totals,rolls=report['switches'],cases=cases)


def report(prepared):
    raw = (ROOT/'docs/research/subing-original-holding98.md').read_bytes()
    require(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PROTOCOL')
    market = Market(*prepared[:2])
    return dict(protocol=PLAN,results={t:report_account(market,t) for t in (1,2)})


if __name__=='__main__':
    print(single.chain.store(OUTPUT,report(single.chain.h.prepare(market_only=True))))
