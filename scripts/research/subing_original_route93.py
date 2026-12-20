"""Offline Original. Recompute completed JM15 decisions again at the minute clock."""
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import asdict, is_dataclass
from decimal import Decimal
from hashlib import sha256
from itertools import groupby

from scripts.research import subing_adaptive_verify81 as audit
from scripts.research import subing_original_forward93 as forward
from scripts.research import subing_original_integrated87 as old
from scripts.research import subing_original_periods90 as periods

adm, chain = forward.admission, old.chain
PLAN = '3dfd0d3e84f7d873845b9399a1d38af6f3328c5ffd974fc292f012a951cf237f'
VERSION = 'subing_original93_jm15_clocked_native_v1'
ARM = 'original_clocked93'
OUTPUT = chain.ROOT/'output/subing-original-93/route'
TERMS = '2dc0eec025520864d88240319d81689f38fb1f89c56d72e6558ed094e5debaa0'


def check(ok, reason):
    if not ok:
        raise ValueError('ROUTE93_'+reason)


def protocol():
    old.protocol()
    forward.check_plan()
    raw = (chain.ROOT/'docs/research/subing-original-route93.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PLAN')


def visible(tape, instrument_day, stamp):
    """Include today's completed rows and two predecessors. No same-clock higher bar."""
    start = instrument_day.sessions[0].start
    series = {}
    for f in ('15m','30m','60m'):
        times = tape.ends[f]
        first = max(0,bisect_left(times,start)-2)
        stop = (bisect_right if f=='15m' else bisect_left)(times,stamp)
        series[f] = dict(bars=tape.rows[f][first:stop])
    return adm.TAPE(dict(product=tape.product, physical_contract=tape.contract, frequencies=series))


def batch(prepared, calendar, library):
    ex, physical, _ = prepared
    windows = adm._calendar(ex)
    rows = {}
    for key, part in physical.items():
        tape = adm.TAPE(part.item)
        check(key==part.contract==tape.contract and tape.product=='jm', 'CONTRACT')
        for cross in periods.verify_crosses(part,'15m',windows):
            stamp = adm.AT(cross['bar_end'])
            day = adm.DAY(cross['trading_day'])
            check(stamp not in rows and ex.rank1_by_day[day]==key, 'RANK')
            rows[stamp] = forward.admit(tape,cross,calendar[key,day],library)
    return dict(sorted(rows.items()))


def _stable(value):
    if is_dataclass(value):
        return _stable(asdict(value))
    if isinstance(value, dict):
        return {k:_stable(v) for k,v in value.items()}
    if isinstance(value,(tuple,list)):
        return [_stable(x) for x in value]
    if isinstance(value,(set,frozenset)):
        return sorted(value)
    return value


class Replay(old.base.Replay):
    """Input is the verified market package. Caller-supplied decisions are not accepted."""
    runs = ((ARM,1),)
    probes = {}
    original_routes = {ARM:forward.POLICY}
    directory = OUTPUT
    protocol = PLAN
    version = VERSION

    def __init__(self, prepared):
        from scripts.research import subing_original_holding93 as holding
        protocol()
        ex, physical, _ = prepared
        self.calendar = {(c.contract,c.sessions[0].trading_day):c for c in ex.calendar}
        check(len(self.calendar)==len(ex.calendar),'DUPLICATE_CALENDAR')
        self.library = forward.load_library()
        self.origin = chain.digest((ex.sources, {k:p.identity for k,p in physical.items()},
                                    forward.PLAN,forward.LIBRARY,holding.POLICY))
        days = sorted(ex.rank1_by_day)
        self.market_window = f'JM15_{days[0]}_{days[-1]}'
        rows = batch(prepared,self.calendar,self.library)
        seal = chain.store(self.directory/'signals',dict(protocol=PLAN,arm=ARM,original=self.origin,
                           geometry=forward.POLICY,scale=forward.LIBRARY,rows=list(rows.values()))).stem
        super().__init__(prepared,ARM,1,(rows,forward.LIBRARY,seal))
        holding.install(self)
        self.mode = VERSION
        self.policy = ':'.join((VERSION,forward.POLICY,holding.POLICY,self.policy))
        book = self.book
        check(not book.tape,'INITIAL_STATE')
        self.book = type(book)(chain.digest((book.run_id,self.policy)),book.policy,calendar=book.calendar)
        self.visited = []
        self._current = None
        self.offset = 0
        self._at_boundary = True

    def confirm_original(self,minute,row):
        # Only valid within advance() after an independent prefix calculation.
        return (self._current is not None and self._current[0] is minute and self._current[1]==row
                and self.arm==ARM and self.scale_hash==forward.LIBRARY and row['intent'] is None
                and row['action']==row['before_range']=='OPEN_'+row['side'] and row['aligned']
                and row['geometry']=='NEAR' and row['range_reason']==adm.opening.P17)

    def attempt(self,minute,row,changed):
        check(self.confirm_original(minute,row),'UNBOUND_ATTEMPT')
        source,plan,review = self._preflight(minute,row,changed)
        if review['verdict'] in ('RECHECK_ORDER_PRECONDITIONS','P7_REVIEW_RECOVERY_OPPORTUNITY'):
            return self._reviewed_attempt(minute,row,changed,source,review)
        # An otherwise valid decision can be ineligible at this account clock.
        # Record the rejection without creating an intent or stopping later minutes.
        reason = review['verdict']
        if reason=='P6_NOT_ESTABLISHED':
            check(plan is not None and plan.status!='P6_RISK_ESTIMATED','SIZING_REJECTION')
            reason = plan.status
        self.attempts.append(dict(contract=row['contract'],at=row['at'],known_at=row['confirmed_at'],
                                  side=row['side'],evidence=row['evidence'],status=reason))
        self.reviews.append(review)

    def advance(self,batch):
        check(self._at_boundary,'RECOVERY_REQUIRED')
        stop = self.offset+len(batch)
        check(batch and batch==self.minutes[self.offset:stop] and
              (stop==len(self.minutes) or self.minutes[stop].execution.bar.bar_end>
               batch[-1].execution.bar.bar_end), 'MINUTE_SEQUENCE')
        # Leave the instance unusable after interrupted processing, even if the
        # native ledger already accepted a fill before its manager failed.
        self._at_boundary = False
        self._process(batch)
        self.offset = stop
        self._at_boundary = True

    def _process(self,batch):
        minute, = (m for m in batch if m.active_rank1)
        bar = minute.execution.bar
        stamp, key = bar.bar_end, bar.physical_contract
        check((stamp in self.rows)==(stamp in self.crosses),'MISSING_DECISION')
        if stamp not in self.crosses:
            return super().advance(batch)
        cross = self.crosses[stamp]
        sessions = self.calendar[key,bar.trading_day]
        tape = visible(self.segments[key][0],sessions,stamp)
        actual = forward.admit(tape,cross,sessions,self.library)
        check(actual==self.rows[stamp] and actual['close']==bar.close
              and actual['confirmed_at']==stamp+forward.TICK and actual['contract']==key
              and actual['day']==str(bar.trading_day)
              and minute.received_at==max(m.received_at for m in batch)==stamp,
              'PREFIX_OR_EXECUTION')
        self._current = (minute,actual)
        try:
            super().advance(batch)
            self.visited.append(actual)
        finally:
            self._current = None

    def checkpoint(self):
        # The checkpoint is a witness, never an imported order, position or model state.
        check(self._at_boundary and self._current is None and self.offset>0,'EMPTY_OR_PARTIAL')
        fields = ('state','cursor','opening_fill','last_endpoint','managed','completed_count',
                  'interrupted','_s1_first','_s1_second')
        managers = {key:{k:_stable(getattr(m,k)) for k in fields} for key,m in self.managers.items()}
        return dict(run=self.book.run_id,offset=self.offset,
                    ledger=chain.digest(chain.base.journal.projection(self.book)),
                    managers=chain.digest(managers),
                    stream=chain.digest((self.visited,self.reviews,self.attempts,self.managed,
                                         self.switches,self.daily,self.peak,self.dd)))

    def through(self,stop):
        check(type(stop) is int and self.offset<=stop<=len(self.minutes),'OFFSET')
        for _,group in groupby(self.minutes[self.offset:stop],key=lambda m:m.execution.bar.bar_end):
            self.advance(tuple(group))
        return self

    @classmethod
    def recover(cls, prepared, witness):
        fresh = cls(prepared)
        check(witness.get('run')==fresh.book.run_id,'RUN')
        fresh.through(witness['offset'])
        check(fresh.checkpoint()==witness,'RESTART_PREFIX')
        return fresh

    def drive(self):
        self.through(len(self.minutes))
        check(tuple(d['day'] for d in self.daily)==tuple(sorted(self.settlements))
              and chain.digest(self.visited)==self.signal_hash and len(self.reviews)==len(self.attempts)
              ==sum(r['action'].startswith('OPEN_') for r in self.visited),
              'STREAM_OR_REVIEW')
        return self


def study():
    from scripts.research import subing_original_holding93 as holding
    prepared = chain.h.prepare(market_only=True)
    ex, physical, _ = prepared
    check(ex.sources['snapshot']==TERMS and chain.digest(
        {k:p.identity for k,p in physical.items()})==adm.SCOPE.PHYSICAL,'ARCHIVES')
    split = next(i for i,m in enumerate(ex.minutes) if m.execution.bar.bar_end==prepared[2])
    run = Replay(prepared).through(split)
    marker = run.checkpoint()
    run.drive()
    report = chain.h.c.audited_report(run)
    report.update(protocol=PLAN,proof=run.proof,management_policy=holding.POLICY,
                  discipline=old.base.discipline.PLAN,preflight=run.reviews,fee_factor=Decimal(1),
                  slippage_ticks=1,b17=run.b17_reclassifications)
    pin = chain.store(OUTPUT/'accounts',report).stem
    current = chain.read(OUTPUT/'accounts',pin)
    baseline = chain.read(old.OUTPUT/'accounts',old.PINS[0])
    check(current['mode']==VERSION and current['arm']==ARM and current['run_id']!=baseline['run_id']
          and current['scale']==forward.LIBRARY and current['signals']==forward.MARKET87
          and current['signals']==chain.digest(current['signal_decisions'])
          and all(current[k]==baseline[k] for k in ('terms','factors','signal_decisions','attempts','order_events',
                'fills','ledger_commands','daily','closed','minute_count','fees','settled_net','positions',
                'pending','management','switches','preflight')), 'HISTORICAL_REGRESSION')
    restored = audit.restore_native(current,ex,1)
    restarted = Replay.recover(prepared,marker).drive()
    check(restarted.checkpoint()==run.checkpoint(),'RESTART_END')
    return chain.store(OUTPUT,dict(protocol=PLAN,policy=VERSION,account=pin,proof=run.proof,
                       restart=marker,terminal=run.checkpoint(),
                       baseline=old.PINS[0],library=forward.LIBRARY,restored=restored,
                       actions=Counter(r['action'] for r in run.visited),
                       minutes=current['minute_count'],days=len(current['daily']),
                       switches=len(current['switches']),attempts=len(run.attempts)))


def compare_shared(single, shared):
    """The two archives use different source hashes. All market values must still agree."""
    scope = {r['at']:r for r in single if r['day'] in shared['days']}
    matched = []
    for item in shared['rows']:
        b = item['account'].get('admission')
        if b is None:
            continue
        a = scope.pop(b['at'],None)
        sources = ('source','previous_source','evidence')
        check(a and a.keys()==b.keys() and all(a[k] and b[k] for k in sources)
              and all(a[k]==b[k] for k in a if k not in (*sources,'upper_evidence')), 'SHARED_SIGNAL')
        left,right = a['upper_evidence'],b['upper_evidence']
        check(left.keys()==right.keys()=={'30m','60m'} and all(
              x.keys()==y.keys() and x['source'] and y['source'] and x['previous'] and y['previous']
              and all(x[k]==y[k] for k in x if k not in ('source','previous'))
              for f,x in left.items() for y in (right[f],)), 'SHARED_UPPER')
        matched.append(dict(at=a['at'],contract=a['contract'],action=a['action'],
                            single=a['evidence'],shared=b['evidence']))
    check(not scope and len(matched)==2,'SHARED_COVERAGE')
    return matched


def joint(result):
    from scripts.research import subing_original_portfolio93 as portfolio
    summary = chain.read(OUTPUT,result)
    check(summary['protocol']==PLAN and summary['policy']==VERSION,'SINGLE_POLICY')
    single = chain.read(OUTPUT/'accounts',summary['account'])
    shared = portfolio.run()
    matched = compare_shared(single['signal_decisions'],shared)
    peer = chain.store(OUTPUT/'shared',shared).stem
    return chain.store(OUTPUT,dict(protocol=PLAN,single=result,shared=peer,matched=matched))


if __name__=='__main__':
    print(joint(study().stem))
