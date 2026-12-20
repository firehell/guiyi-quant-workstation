"""Restore shared physical market commands without granting unproved order rights."""
from argparse import ArgumentParser
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, replace
from datetime import date, timedelta
from decimal import Decimal as D
from functools import lru_cache
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_inputs import ExecutionBar, StrategyBar
from guiyi_quant.subing_original.account import ExecutionMinute, MinuteBatch
from guiyi_quant.subing_original_discipline import SessionProof
from guiyi_quant.subing_original_risk23 import InstrumentDay
from scripts.research import subing_original_cost99 as cost
from scripts.research import subing_original_exposure100 as exposure
from scripts.research import subing_original_minutes98 as minutes
from scripts.research import subing_original_portfolio93 as short
from scripts.research.subing_phase2_replay_inputs import _reviewed_sh_bounds

POLICY = 'subing_original101_shared_physical_clock_v1'
INV = minutes.inv
WINDOWS = tuple(minutes.PINS)
TICK = timedelta(microseconds=1)
PRICE_FIELDS = (*minutes.PRICE,'volume','open_interest')


def require(ok, code):
    if not ok:
        raise ValueError('EXECUTION101_'+code)


def bounds_evidence(product, contract, day, term, lc, sh):
    row = lc['rows'].get(str(day)) if product=='lc' and contract==lc['contract'] else None
    if row is not None:
        return dict(source=lc['source'],minimum_open=row['minimum_open'],upper=row['maximum_per_market_order'],
                    cap=row['daily_opening_cap'],cap_status='EXACT_DAY_CAP' if row['daily_opening_cap'] is not None
                    else 'NO_CAP_IN_REVIEWED_DAY')
    if product=='sh' and (rules:=sh.get((contract,day))) is not None:
        lo,hi,source = rules
        require(term.minimum_qty>=lo and term.maximum_qty is not None and term.maximum_qty<=hi,'SH_BOUND_CONFLICT')
        return dict(source=source,minimum_open=lo,upper=hi,cap=None,cap_status='DAILY_CAP_UNPROVEN')
    return None


@dataclass(frozen=True, slots=True)
class Instrument:
    product: str
    contract: str
    day: date
    role: str
    calendar: InstrumentDay
    minutes: tuple[ExecutionMinute,...]
    settlement: D
    archive_bounds: tuple[int,int | None]
    market_rule: dict | None
    blockers: tuple[str,...]


def instrument(product, contract, day, role, record, entry, term, market_rule):
    require((record['day'],role,term.facts.physical_contract,term.facts.trading_day)==
            (str(day),entry['target']['role'],contract,day) and record['terms']==_wire(asdict(term)),
            'PHYSICAL_DAY_TERMS')
    typed = minutes.typed_day(record)
    sessions = typed['sessions']
    known = sessions[0].start-TICK
    clock_source = payload_hash((POLICY,entry['payload'],product,contract,day,record['sessions']))
    calendar = InstrumentDay(contract,tuple(SessionProof(day,s.start,s.end,known,clock_source) for s in sessions))
    require(tuple(b.bar_end for b in typed['bars'])==minutes.session_ends(record['sessions']), 'COMPLETE_SMALL_SESSIONS')
    blockers = ['TRADING_PUBLICATION_TIME_UNPROVEN','SETTLEMENT_PUBLICATION_TIME_UNPROVEN']
    if market_rule is None:
        blockers.append('MARKET_SPECIFIC_ORDER_RULE_UNPROVEN')
    elif market_rule['cap_status']=='DAILY_CAP_UNPROVEN':
        blockers.append('DAILY_OPENING_CAP_UNPROVEN')
    if term.maximum_qty is None and market_rule is None:
        blockers.append('ORDER_MAXIMUM_UNPROVEN')
    rows = []
    for b in typed['bars']:
        at = b.bar_end
        require(b.trading_day==day,'MINUTE_TRADING_DAY')
        opening = next(s.start for s in sessions if s.start<at<=s.end)
        line = StrategyBar(product,contract,'1m',at,day,*(getattr(b,k) for k in PRICE_FIELDS),
                           f"{entry['source_sha256']}:{at.isoformat()}",at,session_open_at=opening,
                           session_close_at=sessions[-1].end)
        # Keep the retrospective proxy usable to project prices. Unknown limits block native fills.
        rows.append(ExecutionMinute(ExecutionBar(line,term.facts),at,known,role=='rank1',None,None))
    return Instrument(product,contract,day,role,calendar,tuple(rows),term.settlement,
                      (term.minimum_qty,term.maximum_qty),market_rule,tuple(blockers))


@dataclass(frozen=True, slots=True)
class DayTape:
    trading_day: date
    active: tuple[Instrument,...]
    outgoing: tuple[Instrument,...]
    missing_outgoing: tuple[dict,...]
    batches: tuple[MinuteBatch,...]

    @property
    def calendar(self):
        return tuple(x.calendar for x in (*self.active,*self.outgoing))

    def require_executable(self):
        gaps = {f'{x.product}:{x.contract}:{x.role}':x.blockers for x in (*self.active,*self.outgoing) if x.blockers}
        if missing := self.missing_outgoing:
            gaps.update({f"{r['product']}:{r['contract']}:outgoing":(r['status'],) for r in missing})
        if gaps:
            raise ExecutionBlocked(self.trading_day,gaps)
        return self.batches


class ExecutionBlocked(ValueError):
    def __init__(self, day, gaps):
        super().__init__('EXECUTION101_REQUIRED_EXECUTION_FACTS_MISSING')
        self.trading_day, self.gaps = day,gaps


class Window:
    """Fixed 98 manifests. Retain only active physical segments when walking trading days."""
    def __init__(self, window):
        require(window in WINDOWS,'WINDOW_SCOPE')
        self.window, self.pin = window,minutes.PINS[window]
        pinned = minutes.inspect(self.pin)
        targets, self.archive = minutes.registered(window)
        require(pinned['terms']==self.archive.source_hashes and
                [r['target'] for r in pinned['entries']]==_wire([asdict(t) for t in targets]),'MANIFEST_TARGET_SET')
        self.entries = {}
        for target,entry in zip(targets,pinned['entries'],strict=True):
            require(bool(entry['payload'])==(entry['status'] in minutes.PROVEN),'PAYLOAD_AUTHORITY')
            for day in target.days:
                key = (target.product,day,target.role)
                require(key not in self.entries,'DUPLICATE_PRODUCT_DAY_ROLE')
                self.entries[key] = entry
        self.days = tuple(sorted({d for _,d in self.archive.owners}))
        _,audit = INV.sources(INV.ROOT)
        self.lc = audit['lc_market_order_supplement']
        self.sh = _reviewed_sh_bounds({},*self.archive.window)
        self.segment = lru_cache(maxsize=19)(self._segment)

    def _segment(self, product, day, role):
        # `day` is the segment's first date, so subsequent dates share a single verified body.
        entry = self.entries[product,day,role]
        body = minutes.load(minutes.OUTPUT/'segments',entry['payload'],compressed=True)
        require(body['target']==entry['target'] and all(entry[k]==v for k,v in minutes.validate(body).items()),
                'SEGMENT_PROVENANCE')
        return {date.fromisoformat(r['day']):r for r in body['days']}

    def physical_day(self, product, day, role='rank1'):
        entry = self.entries.get((product,day,role))
        require(entry is not None,'DAY_NOT_REGISTERED')
        require(entry['status'] in minutes.PROVEN,'PHYSICAL_MINUTE_UNPROVEN')
        target = entry['target']
        contract = target['contract']
        if role=='rank1':
            require(self.archive.owners[product,day]==contract,'RANK1_IDENTITY')
        else:
            previous = date.fromisoformat(target['previous_day'])
            require(self.archive.owners[product,previous]==contract and self.archive.owners[product,day]==target['next_contract'],
                    'OUTGOING_IDENTITY')
        record = self.segment(product,date.fromisoformat(target['days'][0]),role)[day]
        term = self.archive.terms.get((contract,day))
        require(term is not None,'DATED_EXECUTION_TERMS_UNPROVEN')
        rule = bounds_evidence(product,contract,day,term,self.lc,self.sh)
        return instrument(product,contract,day,role,record,entry,term,rule)

    def day(self, day):
        require(day in self.days,'WINDOW_TRADING_DAY')
        active,outgoing,missing = [],[],[]
        for product in INV.PRODUCTS:
            if (product,day) not in self.archive.owners:
                continue
            active.append(self.physical_day(product,day))
            entry = self.entries.get((product,day,'outgoing'))
            if entry is not None:
                target = entry['target']
                if entry['status'] in minutes.PROVEN:
                    outgoing.append(self.physical_day(product,day,'outgoing'))
                else:
                    missing.append(dict(product=product,contract=target['contract'],day=day,
                                        next=target['next_contract'],status=entry['status'],diagnostic=entry.get('diagnostic')))
        by_clock = defaultdict(list)
        for x in (*active,*outgoing):
            for row in x.minutes:
                by_clock[row.received_at].append(row)
        batches = tuple(MinuteBatch(tuple(group)) for _,group in sorted(by_clock.items()))
        require(batches and all(len({r.execution.bar.physical_contract for r in b.rows})==len(b.rows)
                                for b in batches),'PHYSICAL_CLOCK_COLLISION')
        return DayTape(day,tuple(active),tuple(outgoing),tuple(missing),batches)


def _clock_and_leg(row):
    return row.received_at,row.execution.bar.physical_contract


def jm_same(day, reference, calendars, marks):
    selected = tuple(r for x in (*day.active,*day.outgoing) if x.product=='jm' for r in x.minutes)
    expected = reference.pop(day.trading_day)
    require(len(selected)==len(expected),'JM_NATIVE_COUNT')
    for row,old in zip(sorted(selected,key=_clock_and_leg),expected,strict=True):
        a,b = row.execution.bar,old.execution.bar
        names = ('product','physical_contract','frequency','trading_day','bar_end','confirmed_at',
                 'session_open_at','session_close_at',*PRICE_FIELDS)
        require((row.execution.facts,row.active_rank1,row.received_at,row.facts_known_at)==
                (old.execution.facts,old.active_rank1,old.received_at,old.facts_known_at) and
                all(getattr(a,k)==getattr(b,k) for k in names),'JM_NATIVE_PHYSICAL_PARITY')
    for item in (*day.active,*day.outgoing):
        if item.product=='jm':
            k = (item.contract,day.trading_day)
            require(item.settlement==marks.pop(k) and
                    [(s.start,s.end,s.known_at) for s in item.calendar.sessions]==
                    [(s.start,s.end,s.known_at) for s in calendars.pop(k).sessions],'JM_NATIVE_CALENDAR_TERMS')
    return len(selected)


def summarize(window):
    source = Window(window)
    jm = INV.roll.read_jm(INV.FROZEN_JM[window],window=window)
    reference = defaultdict(list)
    for row in jm.minutes:
        reference[row.execution.bar.trading_day].append(row)
    for records in reference.values():
        records.sort(key=_clock_and_leg)
    calendars = {(r.contract,r.sessions[0].trading_day):r for r in jm.calendar}
    marks = dict(jm.physical_settlement)
    counts,rules,gaps = Counter(),Counter(),[]
    last = None
    for d in source.days:
        day = source.day(d)
        first,close = (b.rows[0].received_at for b in (day.batches[0],day.batches[-1]))
        require(last is None or last<first,'TRADING_DAY_REGRESSION')
        last = close
        counts.update(dict(days=1,clocks=len(day.batches),active_product_days=len(day.active),
                           active_bars=sum(len(x.minutes) for x in day.active),
                           outgoing_bars=sum(len(x.minutes) for x in day.outgoing),
                           outgoing_days=len(day.outgoing),missing_outgoing=len(day.missing_outgoing),
                           jm_minutes=jm_same(day,reference,calendars,marks)))
        try:
            day.require_executable()
        except ExecutionBlocked as blocked:
            gaps.append(dict(day=d,first=first,close=close,blocked=blocked.gaps,missing_old=day.missing_outgoing))
        for item in day.active:
            rules.update(item.blockers)
            if item.market_rule is not None:
                rules[item.product+'_REVIEWED_MARKET_RULE'] += 1
            if item.archive_bounds[1] is None:
                rules[item.product+'_GENERIC_MAXIMUM_UNPROVEN'] += 1
    require(not reference and not calendars and not marks,'JM_ARCHIVE_EXHAUSTIVE')
    source.segment.cache_clear()
    return dict(pin=source.pin,counts=dict(counts),rules=dict(rules),blocked_days=gaps)


def short_window():
    result = short.run()
    strict = Counter(row['signal']['action'] for row in result['rows'])
    routed = [dict(at=r['signal']['confirmed_at'],reason=r['account']['admission']['reason'],
                   range=r['account']['admission']['range_reason'],execution=r['account']['result'])
              for r in result['rows'] if 'admission' in r['account']]
    require(len(routed)==2 and all(r['execution']=='NO_ORIGINAL_ENTRY' for r in routed) and
            result['restart_equal'] and not any(r['positions'] or r['cumulative_fills'] for r in result['days'].values()),
            'FIXED_SHORT_WINDOW_RECONCILIATION')
    return dict(tape=result['tape_sha256'],signal=result['signal_sha256'],days=result['days'],strict=dict(strict),
                routable=routed,results=result['results'],restart=result['restart'],e8=result['e8'],
                jm_terms=short_jm_terms(result['days']))


def short_jm_terms(ledger_days):
    """Bind 99's approved exact-day JM rules to both actual shared-account trading days."""
    market = short.source.load_market()
    groups = short.prior.previous.inputs._group_minutes(market['minutes'])
    days = tuple(date.fromisoformat(d) for d in ledger_days)
    costs = cost.cost_days(cost.default_index(),'JM2605',days)
    out = []
    for d,c in costs.items():
        rows = groups['jm',d]
        require(rows,'SHORT_JM_MINUTES')
        f = rows[0].execution.facts
        require(c.rank1 and c.contract==f.physical_contract and c.trading_day==f.trading_day and
                f.fees==replace(c.fees,source_id=f.fees.source_id) and
                (c.long_margin_ratio,c.short_margin_ratio)==(f.long_margin_ratio,f.short_margin_ratio) and
                all(m.execution.facts==f and (m.minimum_order,m.maximum_order)==(c.minimum_order,c.maximum_order)
                    for m in rows),'SHORT_JM_DATED_TERMS')
        old = ledger_days[str(d)]
        require(not old['positions'] and not old['cumulative_fills'] and D(old['margin'])==0 and
                D(old['settlement_equity'])==D(old['cash']),'SHORT_JM_SETTLEMENT')
        out.append(dict(day=d,minutes=len(rows),source=c.row_sha256,market_rules=c.order_terms_sha256,
                        generic=(c.minimum_order,c.maximum_order),market=(c.market_minimum_order,c.market_maximum_order),
                        day_open_cap=c.daily_opening_cap,settlement_margin=D(0),
                        trading_clock=exposure.clock_status(c,rows[0].received_at,'trading'),
                        settlement_clock=exposure.clock_status(c,rows[-1].received_at,'settlement')))
    return out


def study(windows=WINDOWS):
    return _wire(dict(policy=POLICY,short=short_window(),windows={w:summarize(w) for w in windows},
                      e8='MISSING_AUTONOMOUS_SHARED_EXECUTION_AND_POINT_IN_TIME_TERMS'))


def main():
    parser = ArgumentParser()
    parser.add_argument('--window',choices=WINDOWS,action='append')
    parser.add_argument('--full',action='store_true')
    args = parser.parse_args()
    result = study(args.window or WINDOWS)
    digest = payload_hash(result)
    if not args.full:
        for item in result['windows'].values():
            item['blocked_days'] = len(item['blocked_days'])
    print(json.dumps(result | {'full_sha256':digest},sort_keys=True,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
