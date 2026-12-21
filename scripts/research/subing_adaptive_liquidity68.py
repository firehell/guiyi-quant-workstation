"""Apply the existing fixed-minute delay to the frozen joint policy and mixed costs."""
from collections import defaultdict
from dataclasses import asdict, replace
from datetime import date
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_original.account import MinuteBatch
from scripts.research import subing_adaptive_feasible67 as prior

l, t, f, j, h, c, w = prior.l, prior.t, prior.f, prior.j, prior.h, prior.c, prior.w
base, AT, ZERO = l.base, prior.AT, prior.ZERO
PLAN = 'edbf565cf4a6fecab549c6458dc089fec416dea44e464af081ed5b6954b3d300'
SOURCE = prior.SOURCE
OUTPUT = f.ROOT/'output/subing-adaptive-68/liquidity'
EARLY_END = date(2024,3,31)


def check(ok, reason):
    if not ok:
        raise ValueError('LIQUIDITY68_'+reason)


class Account(t.Account):
    estimate = l.Account.estimate

    def __post_init__(self):
        super().__post_init__()
        check(isinstance(self.policy,l.Policy) and self.policy.exit_ticks==1,'POLICY')
        self._exit_policy = replace(self.policy,slippage_ticks=1)

    def _try_close(self,row,received):
        if row.execution.bar.physical_contract not in self.pending_exits:
            return super()._try_close(row,received)
        policy = self.policy
        self.policy = self._exit_policy
        try:
            return super()._try_close(row,received)
        finally:
            self.policy = policy


def prepare():
    raw = (f.ROOT/'docs/research/subing-adaptive-liquidity68.md').read_bytes()
    body, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(body).hexdigest()==PLAN,'PROTOCOL')
    refs, source = prior.protocol()
    prepared = h.prepare(market_only=True)
    origins, late, _, narrow = j.protocol()
    waits, filtered, _ = j.prove_filter(prepared,j.geometry(origins[1][1]),narrow)
    check(c.short._wire(list(filtered.values()))==refs[1][1]['signal_decisions'],'SOURCE_SIGNALS')
    return prepared, late, waits, refs, source


def report(run, ticks, parent):
    book = run.book
    recovered = Account(book.run_id,book.policy,calendar=book.calendar)
    projection = base.journal.projection(book)
    compact, offset = [], 0
    for command in book.tape:
        if isinstance(command,MinuteBatch):
            actual = run.minutes[offset:offset+len(command.rows)]
            check(command.rows==actual,'RESTORE_MINUTES')
            recovered.apply(MinuteBatch(actual))
            offset += len(actual)
        else:
            raw = base.journal.record(command)
            compact.append(dict(after=offset,command=raw))
            recovered.apply(base.journal._command(raw))
    check(offset==len(run.minutes) and projection==base.journal.projection(recovered) and
          (book.fills,book.order_events,book.daily,book._timing_pending)==
          (recovered.fills,recovered.order_events,recovered.daily,recovered._timing_pending),'RESTORE_ACCOUNT')
    fills = {leg.fill_id:leg for leg in book.fills}
    closed = [dict(contract=r.contract,entry=fills[r.fill_ids[0]].fill_at,side=fills[r.fill_ids[0]].side,
                   exit=r.closed_at,net=r.gross-r.fees,legs=r.fill_ids) for r in book.closed_rounds]
    pending = [asdict(x) for x in (*book.pending_opens.values(),*book.pending_exits.values())]
    return dict(protocol=PLAN,source=SOURCE,parent=parent,fee_factor=D(1),entry_ticks=ticks,exit_ticks=1,
                version=run.policy,run_id=book.run_id,window=run.window,terms=run.archives[0],factors=run.archives[1],
                signals=run.signal_hash,switches=run.switches,lane=run.lane,costs=run.profile,minute_count=offset,
                fees=sum((x.fee for x in book.fills),ZERO),gross=sum((x.gross for x in book.fills),ZERO),
                settled_net=run.daily[-1]['equity']-book.policy.initial_cash,minute_drawdown=run.dd,
                closed=closed,pending_orders=len(pending),ending_lots=sum(p.quantity for p in book.positions.values()),
                attempts=run.attempts,management=run.managed,daily=run.daily,projections=projection,
                ledger_commands=compact,fills=[asdict(x) for x in book.fills],order_events=[asdict(x) for x in book.order_events],
                arm=run.arm,mode=run.mode,scale=run.scale_hash,withheld=run.withheld,
                signal_decisions=list(run.rows.values()),positions=[asdict(x) for x in book.positions.values()],pending=pending)


def replay(context, ticks):
    prepared, late, waits, refs, _ = context
    digest, ref = refs[ticks]
    run = h.Replay(prepared,'rank59','base',late)
    run.rows = j.filt.filtered(run.rows,waits)
    run.signal_hash = w.payload_hash(list(run.rows.values()))
    check((run.signal_hash,run.scale_hash,c.short._wire(list(run.rows.values())))==
          (ref['signals'],ref['scale'],ref['signal_decisions']),'REPLAY_SIGNALS')
    run.arm = ref['arm']
    run.profile = f'liquidity68_delay_open{ticks}_exit1'
    run.policy = ref['version']+':'+PLAN
    old = run.book
    policy = l.Policy(**dict(asdict(old.policy),slippage_ticks=ticks,exit_ticks=1))
    ident = w.payload_hash((ref['run_id'],run.policy,run.signal_hash,ticks))
    run.book = Account(ident,policy,calendar=old.calendar)
    result = base.entry.store(OUTPUT/'accounts',report(run.drive(),ticks,digest)).stem
    print('delayed',ticks,result,flush=True)
    return result


def opening_change(before, after, side, multiplier):
    if before['quantity']!=after['quantity']:
        return None
    sign = 1 if side=='LONG' else -1
    price = sign * (D(before['price'])-D(after['price'])) * before['quantity'] * multiplier
    fee = D(before['fee'])-D(after['fee'])
    return dict(price=price,fee=fee,net=price+fee)


def time_bridge(old, new, before, after, market, ticks):
    comparison = t.compare(old,new,before,after,market,ticks,ticks)
    rows, totals = [], defaultdict(lambda:dict(count=0,net=ZERO,entry_price=ZERO,entry_fee=ZERO,other=ZERO))
    for item in comparison['rows']:
        anchor = item['anchor']
        contract,side,at = anchor
        a,b = before.get(anchor),after.get(anchor)
        day = market.rows[contract,at].execution.bar.trading_day
        phase = 'early' if day<=EARLY_END else 'late'
        category = item['group']
        opened = None
        if a and b:
            x,y = a.legs[0],b.legs[0]
            m,n = (market.rows[contract,AT(z['fill_at'])].execution for z in (x,y))
            check(m.facts.multiplier==n.facts.multiplier and m.facts.tick_size==n.facts.tick_size and
                  n.bar.bar_end==m.bar.bar_end+t.MINUTE,'COMMON_TIME')
            opened = opening_change(x,y,side,m.facts.multiplier)
            if opened is not None:
                signed_movement = (m.bar.close-n.bar.close)*(1 if side=='LONG' else -1)
                check(opened['price']==signed_movement*x['quantity']*m.facts.multiplier,'TIME_CLOSE_NOT_TICK')
                category = 'COMMON_SAME_SIZE'
            else:
                category = 'COMMON_SIZE_CHANGED'
        delta = item['delta']
        for key in (category,phase+'/'+category):
            total=totals[key]
            total['count']+=1
            total['net']+=delta
            total['entry_price']+=opened['price'] if opened else ZERO
            total['entry_fee']+=opened['fee'] if opened else ZERO
            total['other']+=delta-opened['net'] if opened else delta
        rows.append(dict(item,phase=phase,category=category,opening=opened,
                         other=delta-opened['net'] if opened else delta))
    check(sum(a['net'] for key,a in totals.items() if '/' not in key)==D(new['settled_net'])-D(old['settled_net']),
          'TIMING_TOTAL')
    return dict(rows=rows,totals=dict(totals),p7=comparison['p7'],recoveries=comparison['recoveries'])


def direct_examples(edge, reports, rounds, market):
    registries = {name:f.snapshot(r) for name,r in reports.items()}
    result = []
    for r in edge['rows']:
        if r['reason']!='ACTUAL_SAME_MINUTE_QUOTE_BOUNDARY':
            continue
        contract,side,stamp = r['anchor']
        anchor = contract,side,AT(stamp)
        first = AT(r['before']['at'])
        due = first+t.MINUTE
        x,y = (market.rows[contract,at] for at in (first,due))
        a,b = x.execution.bar,y.execution.bar
        check(a.trading_day==b.trading_day and a.session_open_at==b.session_open_at and
              market.candidate_after(contract,anchor[2]+base.p9.TICK)==first,'EXAMPLE_CLOCK')
        qty=r['before']['quantity']
        p,q = (l.frag.quote_at(row,anchor,qty) for row in (x,y))
        check(p['prior_issue'] is None and p['issue']=='SLIPPAGE_OUTSIDE_BAR' and
              p['volume_or_bounds_issue'] is None,'EXAMPLE_FIRST_REJECT')
        observed = {name:t.state(anchor,reg,rounds[name].get(anchor),market,int(name[-1]))
                    for name,reg in registries.items()}
        check(observed['first1']['status']=='FILLED' and observed['first2']['status']=='SLIPPAGE_OUTSIDE_BAR' and
              observed['first1']['at']==observed['first2']['at']==first and all(
                  v['status']!='FILLED' or v['at']==due for k,v in observed.items() if 'delayed' in k),'EXAMPLE_ACCOUNT')
        result.append(dict(anchor=anchor,first=first,due=due,first_quote=p,target_quote=q,accounts=observed))
    check(len(result)==53 and len({r['anchor'] for r in result})==53,'EXAMPLE_COVERAGE')
    return result


def stratified(stats):
    result = {}
    for name,row in stats.items():
        early = [q['net'] for q in row['quarters'] if q['end']<=EARLY_END.isoformat()]
        late = [q['net'] for q in row['quarters'] if q['end']>EARLY_END.isoformat()]
        check((len(early),len(late))==(5,8) and sum(early)+sum(late)==row['net'],'PERIODS')
        result[name] = dict(early=sum(early),late=sum(late))
    return result


def analyze(context, ids):
    prepared, _, _, refs, source = context
    market = f.retry.Market(prepared[0])
    reports, rounds, stats, proof, time = {}, {}, {}, {}, {}
    for ticks,(parent,original) in refs.items():
        changed = f.holding.read(OUTPUT/'accounts',ids[ticks])
        check((changed['protocol'],changed['source'],changed['parent'],changed['entry_ticks'],changed['exit_ticks'],
               D(changed['fee_factor']))==(PLAN,SOURCE,parent,ticks,1,1),'CANDIDATE')
        j.verify_report(changed,dict(original,costs=changed['costs']),original['signal_decisions'],market)
        old,new = 'first'+str(ticks), 'delayed'+str(ticks)
        for name,report_ in ((old,original),(new,changed)):
            reports[name] = report_
            rounds[name] = l.audit_rounds(report_,market,(ticks,1))
            stats[name] = t.metrics(report_,market.execution,market)
            risk=l.frag.recognize_risk(report_,rounds[name])
            stats[name]['p7_halts'] = len(risk['halts'])
        proof[str(ticks)] = dict(timing=t.delay_proof(changed,market,ticks),p6=l.check_plans(changed,market,(ticks,1)))
        time[str(ticks)] = time_bridge(original,changed,rounds[old],rounds[new],market,ticks)
        print('audited',new,changed['settled_net'],flush=True)
    after_low,after_high = reports['delayed1'],reports['delayed2']
    delayed = prior.fixed_path(after_low,after_high,market,rounds['delayed1'],rounds['delayed2'])
    return base.entry.store(OUTPUT,dict(protocol=PLAN,source=SOURCE,accounts=dict(first={k:v[0] for k,v in refs.items()},
                           delayed=ids),stats=stats,stratified=stratified(stats),
                           time_effects=time,deferred_stress=delayed,receipts=proof,
                           old_rejections=direct_examples(source['edges']['1/1:2/1'],reports,rounds,market)))


def study(ids=None):
    context = prepare()
    if ids is None:
        ids = {n:replay(context,n) for n in (1,2)}
    return analyze(context,ids)


if __name__=='__main__':
    print(study())
