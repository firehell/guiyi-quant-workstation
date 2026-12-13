"""Assemble the pinned 15-product market clocks without bypassing execution gates."""
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date, datetime
from decimal import Decimal as D
from hashlib import sha256
from heapq import merge
from itertools import groupby

from app.market_data.aggregation import SessionWindow, expected_intraday_ends
from guiyi_quant.subing_inputs import ExecutionBar, StrategyBar
from guiyi_quant.subing_original.account import ExecutionMinute, MinuteBatch
from scripts.research import subing_original_clock97 as clock
from scripts.research import subing_original_minutes98 as minutes

ROOT, PRODUCTS, WINDOWS, PINS = minutes.ROOT, minutes.PRODUCTS, minutes.WINDOWS, minutes.PINS
OUTPUT = ROOT/'output/subing-original-99/shared'
PLAN = 'ab82f0a003cb9a5ce3e10f91bcdd88591279937d50fb1cb91e9cce75c2d52669'
ORIGIN = '88e837cb14dab0877050ee225e06934ae9f05209c728c437f320baa2194b93af'
VERSION = 'subing_original99_native_shared_inputs_v1'
TICK = clock.TICK
AT, DAY = datetime.fromisoformat, date.fromisoformat
ORDER = {p:i for i,p in enumerate(PRODUCTS)}


def require(ok, reason):
    if not ok:
        raise ValueError('SHARED99_'+reason)


def leg(row):
    bar = row.execution.bar
    return bar.product,bar.physical_contract,row.active_rank1


def complete_batches(scheduled, rows_by_leg, day):
    """Match all and only the scheduled physical legs, including any certified outgoing leg."""
    require(scheduled.keys()==rows_by_leg.keys(),'REQUIRED_LEG_SET')
    expected = defaultdict(set)
    for key,sessions in scheduled.items():
        for at in expected_intraday_ends(sessions,'1m'):
            expected[at].add(key)
    def ordering(row):
        p,c,rank = leg(row)
        return row.received_at,ORDER[p],not rank,c
    last = None
    for at,batch in groupby(merge(*rows_by_leg.values(),key=ordering),key=lambda row:row.received_at):
        current = tuple(batch)
        keys = {leg(row) for row in current}
        require(last is None or last<at,'MINUTE_BATCH_ORDER')
        last = at
        require(len(current)==len(keys) and keys==expected.pop(at,None),'MINUTE_OR_LEG_GAP')
        require(len({contract for _,contract,_ in keys})==len(keys),'DUPLICATE_PHYSICAL_LEG')
        active = {p for p,_,rank in keys if rank}
        require(len(active)==sum(rank for _,_,rank in keys) and all(p in active for p,_,_ in keys),'RANK1_CLOCK')
        require(all(row.execution.bar.bar_end==row.execution.bar.confirmed_at==at and row.facts_known_at<at and
                    row.execution.bar.trading_day==day for row in current),'MINUTE_RECEIPT_CLOCK')
        yield MinuteBatch(current)
    require(not expected,'MISSING_TERMINAL_MINUTES')


def select_signals(batches, records, day):
    """Dispatch the strictly confirmed 97 judgments only after the complete native batch."""
    remaining = dict(records)
    for batch in batches:
        at = batch.rows[0].received_at
        active = {row.execution.bar.product:row.execution.bar for row in batch.rows if row.active_rank1}
        decision = tuple(sorted(remaining.pop(at,()),key=lambda r:ORDER[r['product']]))
        require(len({row['product'] for row in decision})==len(decision),'DUPLICATE_PRODUCT_COHORT')
        for row in decision:
            bar = active.get(row['product'])
            require(bar is not None and row['contract']==bar.physical_contract and DAY(row['day'])==day and
                    AT(row['at'])==at and AT(row['confirmed_at'])==at+TICK and not row['qualified'] and
                    row['manager'] is None,'SIGNAL_OWNER_CLOCK')
            require(len({s['frequency'] for s in row['signals']})==len(row['signals']) and
                    all((s['product'],s['contract'],s['day'],s['at'],s['confirmed_at'])==
                    (row['product'],row['contract'],row['day'],row['at'],row['confirmed_at']) and s['source'] and
                    s['intent'] is None and s['action'] in ('DO_NOT_OPEN','WAIT_EVIDENCE') and
                    (s['frequency']=='1d' or D(s['close'])==bar.close) for s in row['signals']), 'STRICT_COHORT')
        yield at,batch,decision
    require(not remaining,'SIGNAL_MINUTE_MISSING')


def native_day(typed, product, contract, rank, pin, term):
    sessions = typed['sessions']
    final = sessions[-1].end
    for c,s in zip(typed['bars'],(s for s in sessions for _ in expected_intraday_ends((s,),'1m')),strict=True):
        code = f'{pin}:{c.bar_end.isoformat()}'
        bar = StrategyBar(product,contract,'1m',c.bar_end,c.trading_day,c.open,c.high,c.low,c.close,c.volume,
                          c.open_interest,code,c.bar_end,session_open_at=s.start,session_close_at=final)
        yield ExecutionMinute(ExecutionBar(bar,term.facts),c.bar_end,sessions[0].start,rank,term.minimum_qty,term.maximum_qty)


def load_clock():
    sealed = clock.chain.read(clock.OUTPUT,clock.RESULT)
    proof = clock.chain.read(ROOT/'output/subing-original-98/origin',ORIGIN)
    require(sealed['calendar']==clock.CALENDAR and sealed['protocol']==clock.PLAN and proof['clock']==clock.RESULT
            and proof['inputs']==PINS and proof['summary']['crosses']==sealed['summary']['signals']==12734,'CLOCK_PROVENANCE')
    linked = {s['minutes']:s['factors'] for s in proof['segments']}
    require(len(linked)==len(proof['segments'])==82,'MINUTE_TO_FACTOR_LINK')
    calendar = {}
    for identity,days in clock.load_days().items():
        for day,(product,contract,_,sessions) in days.items():
            key = product,day
            require(key not in calendar,'DUPLICATE_DAY')
            calendar[key] = (contract,identity,tuple(SessionWindow(s.start,s.end) for s in sessions))
    by_day = defaultdict(lambda:defaultdict(list))
    for row in sealed['records']:
        by_day[DAY(row['day'])][AT(row['at'])].append(row)
    return calendar,by_day,linked


class Window:
    def __init__(self, name, calendar, signals, linked):
        self.name = name
        self.pin = PINS[name]
        manifest = minutes.inspect(self.pin)
        targets,self.archive = minutes.registered(name)
        self.calendar,self.signals,self.linked = calendar,signals,linked
        require(manifest['window']==name and manifest['terms']==self.archive.source_hashes and
                [s['target'] for s in manifest['entries']]==minutes._wire([asdict(t) for t in targets]),'MANIFEST_SCOPE')
        self.days = defaultdict(list)
        self.gaps = []
        for entry in manifest['entries']:
            target = entry['target']
            product,contract,role = (target[k] for k in ('product','contract','role'))
            for day in map(DAY,target['days']):
                active, factor, _ = calendar[product,day]
                require(active==self.archive.owners[product,day] and
                        (active==contract and linked.get(entry['payload'])==factor if role=='rank1' else
                         active==target['next_contract'] and contract!=active),'RANK1_OWNER')
                gap = dict(day=day,product=product,contract=contract,role=role)
                if entry['payload'] is None:
                    require(role=='outgoing' and entry['status'] not in minutes.PROVEN,'MISSING_PRIMARY')
                    self.gaps.append(gap | dict(reason='OLD_LEG_MINUTES_UNPROVEN',source=entry['status']))
                else:
                    self.days[day].append(entry)
                    term = self.archive.terms.get((contract,day))
                    if term is None:
                        self.gaps.append(gap | dict(reason='DATED_TERMS_MISSING'))
                    elif term.minimum_qty is None or term.maximum_qty is None:
                        self.gaps.append(gap | dict(reason='ORDER_BOUNDS_UNPROVEN'))
                    if entry.get('gaps',{}).get('price_vs_terms_conflict'):
                        self.gaps.append(gap | dict(reason='PRICE_OR_TERMS_CONFLICT'))
        start,end = map(DAY,WINDOWS[name])
        require({k for k in calendar if start<=k[1]<=end}==self.archive.owners.keys() and
                set(self.days)=={d for _,d in self.archive.owners},'NO_DATE_SHRINK')

    def market_stream(self):
        """Produce the proven rows with explicit withheld execution outside this interface."""
        cache = {}
        for day,entries in sorted(self.days.items()):
            scheduled, rows = {},{}
            for entry in entries:
                pin,target = entry['payload'],entry['target']
                if pin not in cache:
                    body = minutes.load(minutes.OUTPUT/'segments',pin,compressed=True)
                    require(body['target']==target and entry['status'] in minutes.PROVEN and
                            all(entry[k]==v for k,v in minutes.validate(body).items()),'SEGMENT_CONTENT')
                    cache[pin] = {DAY(r['day']):r for r in body['days']}
                record = cache[pin].pop(day)
                if not cache[pin]:
                    del cache[pin]
                product,contract,rank = target['product'],target['contract'],target['role']=='rank1'
                key = product,contract,rank
                typed = minutes.typed_day(record)
                _,_,sessions = self.calendar[product,day]
                term = self.archive.terms.get((contract,day))
                require(key not in scheduled and typed['sessions']==sessions and
                        record['terms']==(minutes._wire(asdict(term)) if term else None),'DAY_PAYLOAD_IDENTITY')
                require(term is not None,'NATIVE_MINUTE_REQUIRES_TERMS')
                scheduled[key] = sessions
                rows[key] = native_day(typed,product,contract,rank,pin,term)
            yield day,select_signals(complete_batches(scheduled,rows,day),self.signals.get(day,{}),day)
        require(not cache,'EXCESS_PAYLOAD_DAYS')

    def execution_stream(self):
        require(not self.gaps,'EXECUTION_INPUTS_INCOMPLETE')
        # Preflight every fixed day before returning any executable input.
        for _,batches in self.market_stream():
            for _ in batches:
                pass
        return self.market_stream()


@dataclass
class Prefix:
    source: str
    days: int = 0
    clocks: int = 0
    rows: int = 0
    signals: int = 0
    last: str | None = None
    digest: str = ''

    def consume(self, day, clocks):
        local = sha256()
        counts = Counter()
        terms = {}
        last = self.last
        for at,batch,events in clocks:
            require(last is None or AT(last)<at,'CHRONOLOGY')
            last = at.isoformat()
            counts['clocks']+=1
            local.update(last.encode())
            for row in batch.rows:
                b,f = row.execution.bar,row.execution.facts
                counts['rank1' if row.active_rank1 else 'outgoing']+=1
                if id(f) not in terms:
                    terms[id(f)]=(f,clock.chain.digest(asdict(f)))
                # The payload SHA in source_identity binds all raw fields. Also include the
                # native values that affect the account and the exact dated terms identity.
                local.update(repr((b.product,b.physical_contract,b.trading_day,b.source_identity,
                    b.open,b.high,b.low,b.close,b.volume,b.open_interest,b.session_open_at,b.session_close_at,
                    b.confirmed_at,row.received_at,terms[id(f)][1],row.facts_known_at,
                    row.active_rank1,row.minimum_order,row.maximum_order)).encode())
            for event in events:
                counts['cohorts']+=1
                local.update(clock.chain.digest(event).encode())
                for line in event['signals']:
                    counts[line['action']]+=1
        require(counts['clocks']>0,'EMPTY_DAY')
        self.last=last
        self.days+=1
        self.clocks+=counts['clocks']
        self.rows+=counts['rank1']+counts['outgoing']
        self.signals+=counts['DO_NOT_OPEN']+counts['WAIT_EVIDENCE']
        self.digest=clock.chain.digest((self.source,self.digest,day,local.hexdigest()))
        return counts


def recover(source, timeline, marker):
    require(marker['source']==source and type(marker['days']) is int and marker['days']>0,'CHECKPOINT_SOURCE')
    cursor = Prefix(source)
    for day,part in timeline:
        cursor.consume(day,part)
        if cursor.days==marker['days']:
            break
    require(asdict(cursor)==marker,'CHECKPOINT_PREFIX')
    return cursor


def report():
    raw = (ROOT/'docs/research/subing-original-shared99.md').read_bytes()
    require(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PROTOCOL')
    calendar,signals,linked = load_clock()
    prefix = Prefix(clock.chain.digest((PLAN,PINS,ORIGIN,clock.RESULT)))
    results,marker,owners,restarted = {},None,None,None
    for name,pin in PINS.items():
        current = Window(name,calendar,signals,linked)
        total = Counter()
        if owners:
            first = min(current.days)
            require(all(current.archive.owners[p,first]==c for p,c in owners.items()),'WINDOW_SEAM_OLD_LEG')
        for day,batches in current.market_stream():
            native = tuple(batches)
            total.update(prefix.consume(day,native))
            if marker is None:
                marker = asdict(prefix)
                restarted = recover(prefix.source,Window(name,calendar,signals,linked).market_stream(),marker)
            else:
                restarted.consume(day,native)
        last = max(current.days)
        owners = {p:current.archive.owners[p,last] for p in PRODUCTS}
        require(sum(e['target']['role']=='rank1' for entries in current.days.values() for e in entries)==
                len(current.archive.owners),'PRODUCT_DAY_DENOMINATOR')
        try:
            current.execution_stream()
        except ValueError as error:
            require(str(error)=='SHARED99_EXECUTION_INPUTS_INCOMPLETE','EXECUTION_GATE_FAILURE')
            execution = 'BLOCKED_EXECUTION_INPUTS'
        else:
            execution = 'INPUTS_COMPLETE'
        results[name] = dict(input=pin,counts=total,product_days=len(current.archive.owners),trading_days=len(current.days),
            gaps=current.gaps,gate=Counter((r['role']+'_'+r['reason']) for r in current.gaps),
            execution=execution)
    require(prefix.signals==12734 and sum(r['counts']['rank1'] for r in results.values())==1336500,'FULL_INPUT_TOTAL')
    require(asdict(restarted)==asdict(prefix),'RESTART_TERMINAL')
    return dict(protocol=PLAN,version=VERSION,products=PRODUCTS,clock=clock.RESULT,origin=ORIGIN,
                windows=results,checkpoint=marker,restart_terminal=asdict(restarted),terminal=asdict(prefix),account=None)


if __name__=='__main__':
    print(clock.chain.store(OUTPUT,report()))
