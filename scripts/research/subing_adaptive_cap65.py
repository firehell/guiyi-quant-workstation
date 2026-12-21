"""Permit one JM retry only at the original rejected quote or better."""
from collections import Counter, defaultdict
from dataclasses import replace
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_second64 as s
from scripts.research import subing_adaptive_tail64 as tail

base, history, joint, friction, timing, w, c = s.base, s.history, s.joint, s.friction, s.timing, s.w, s.c
AT, ZERO, grace = s.AT, s.ZERO, s.grace
PLAN = 'f197fbce8a61f6a60e3365021603471487baab80aa10d0206c71637b3e6ac3f0'
REFERENCE = tail.SOURCE
OUTPUT = friction.ROOT/'output/subing-adaptive-65/cap'
LIMIT = 'RETRY_PRICE_WORSE_THAN_FIRST_REJECTED_QUOTE'


def check(ok, reason):
    if not ok:
        raise ValueError('CAP65_' + reason)


def worse(side, first, retry):
    check(side in ('LONG','SHORT') and first.is_finite() and retry.is_finite(),'QUOTE_COMPARISON')
    return retry>first if side=='LONG' else retry<first


class _CapRefused(Exception):
    """Stop the original opening after its admission checks, before any fill."""


class Account(s.Account):
    def __post_init__(self):
        super().__post_init__()
        self._active_retry = None

    def _fill_open(self, row, received):
        contract = row.execution.bar.physical_contract
        order = self.pending_opens[contract]
        identity = order.decision_id
        grant = self._grace_pending.get(identity)
        if grant is not None and grant.matches(row) and self._eligible(row,order.confirmed_at):
            self._active_retry = identity,order.side,self.grants[identity]['initial']['quote']
        try:
            super()._fill_open(row,received)
        except _CapRefused:
            check(identity not in self._grace_pending and contract not in self.pending_opens and
                  contract not in self.positions and self.grants[identity]['retry']['at']==received,'UNFILLED_NATIVE_STATE')
            self._event(identity,contract,received,'REJECTED',LIMIT)
        finally:
            self._active_retry = None

    def _append_fill(self, decision, row, received, side, action, quantity, price, fee_kind, gross):
        # The native caller has checked protection, risk, margin, bounds and
        # liquidity and consumed the request. It has not touched cash or lots.
        active = self._active_retry
        if active is not None and action=='OPEN' and decision==active[0]:
            _,direction,first = active
            check(side==direction and price==self.grants[decision]['retry']['quote'],'RETRY_NATIVE_QUOTE')
            if worse(side,first,price):
                raise _CapRefused
        return super()._append_fill(decision,row,received,side,action,quantity,price,fee_kind,gross)


def protocol():
    raw = (friction.ROOT/'docs/research/subing-adaptive-cap65.md').read_bytes()
    plan,mark,_ = raw.partition('\n## 结果\n'.encode())
    check(mark and sha256(plan).hexdigest()==PLAN,'PROTOCOL')
    earlier,examples = s.protocol()
    index = friction.holding.read(s.OUTPUT,REFERENCE)
    check((index['protocol'],index['source'],index['joint'])==(s.PLAN,s.SOURCE,s.fragility.SOURCE),'SOURCE')
    refs = {}
    for ticks,(origin,baseline) in earlier.items():
        record = index['results'][str(ticks)]
        report = friction.holding.read(s.OUTPUT/'accounts',record['account'])
        check((report['protocol'],report['source'],report['parent'],report['slippage_ticks'],D(report['fee_factor'])) ==
              (s.PLAN,s.SOURCE,origin,ticks,1) and report['signal_decisions']==baseline['signal_decisions'],'PARENT')
        refs[ticks] = origin,baseline,record['account'],report
    selected = tail.winners(index['results']['2']['all_signals'])
    check(len(selected)==2 and all(tuple(r['anchor']) in examples for r in selected),'LOCKED_WINNERS')
    return refs,examples,selected


def replay(prepared, late, ticks, identity, reference, waits):
    run = history.Replay(prepared,'rank59','base',late)
    book = run.book
    run.rows = joint.filt.filtered(run.rows,waits)
    run.signal_hash = w.payload_hash(list(run.rows.values()))
    check(run.signal_hash==reference['signals'] and run.scale_hash==reference['scale'] and
          c.short._wire(list(run.rows.values()))==reference['signal_decisions'] and not book.tape,'SIGNALS')
    run.profile = reference['costs']
    run.policy = reference['version'] + ':' + PLAN
    run.arm = reference['arm']
    new_id = w.payload_hash((reference['run_id'],run.policy,REFERENCE,ticks))
    run.book = Account(new_id,replace(book.policy,slippage_ticks=ticks),calendar=book.calendar)
    report = c.audited_report(run.drive())
    report.update(protocol=PLAN,parent=identity,source=REFERENCE,fee_factor=D(1),slippage_ticks=ticks,
                  grace=grace.grant_report(run))
    return base.entry.store(OUTPUT/'accounts',report).stem


def inspect_grants(report, market, risk_market, ticks, clocks, rounds):
    risk = s.fragility.recognize_risk(report,rounds)
    legs = defaultdict(list)
    for leg in report['fills']:
        legs[AT(leg['fill_at'])].append(leg)
    focus = {AT(g[k]['at']) for g in report['grace'] for k in ('initial','retry') if k in g}
    snapshots,_,_ = s.streak.funding(report,risk_market,legs,focus)
    entries = s.grant_proof(report,market,ticks,clocks,snapshots,risk)
    refusals = {}
    for key,witness in entries.items():
        first,second = witness['quote_before'],witness['quote_after']
        result = witness['terminal']
        if result['status']=='FILLED':
            check(second and not worse(key[1],D(first['quote']),D(second['quote'])),'FILLED_ABOVE_CAP')
        if result['reason']==LIMIT:
            check(result['status']=='REJECTED' and second and second['quote_reason'] is None and
                  worse(key[1],D(first['quote']),D(second['quote'])) and
                  not any(v['decision_id']==witness['decision'] for v in report['fills']),'CAP_WITNESS')
            refusals[key] = witness
    check(len(refusals)==sum(r['reason']==LIMIT for r in report['order_events']),'ALL_CAP_EVENTS')
    return entries,refusals,risk


def compare_retry(ordinary, limited, old, new, market, ticks, rejections):
    outcome = timing.compare(ordinary,limited,old,new,market,ticks,ticks)
    groups = defaultdict(lambda:dict(rounds=0,cash=ZERO,floating=ZERO,net=ZERO))
    direct,changes = [],[]
    for row in outcome['rows']:
        anchor = row['anchor']
        key = anchor[0],anchor[1],anchor[2].isoformat()
        prior,later = old.get(anchor),new.get(anchor)
        must_change = key in rejections
        exact = (must_change and prior is not None and later is None and
                 row['before']['at']==AT(rejections[key]['quote_after']['at']))
        if exact:
            label = 'OLD_RETRY_FILL_REFUSED_ON_SAME_MINUTE'
            direct.append(row)
        elif prior and later:
            label = 'SAME_PATH' if prior.shape==later.shape else 'CHANGED_COMMON_PATH'
        else:
            label = row['group']
        delta = s.fragility.difference(s.fragility.economics(prior),s.fragility.economics(later))
        target = groups[label]
        target['rounds']+=1
        target['cash']+=delta['cash']
        target['floating']+=delta['settlement_mark']
        target['net']+=delta['net']
        if exact or must_change or delta['net'] or row['before']['status']!=row['after']['status']:
            changes.append(dict(row,mechanism=label,economics=delta,cap=rejections.get(key)))
    combined = D(limited['settled_net'])-D(ordinary['settled_net'])
    cap = sum((r['delta'] for r in direct),ZERO)
    check(sum(x['net'] for x in groups.values())==combined,'CAP_NET_BRIDGE')
    return dict(groups=groups,changes=changes,direct_count=len(direct),direct=cap,indirect=combined-cap,delta=combined,
                p7=outcome['p7'],recoveries=outcome['recoveries'])


def result(prepared, refs, examples, selected, clocks, ids):
    ex = prepared[0]
    market,risk_market = s.retry.Market(ex),s.streak.Market(ex)
    results = {}
    for ticks,(baseline_id,baseline,reference_id,reference) in refs.items():
        digest = ids[ticks]
        report = friction.holding.read(OUTPUT/'accounts',digest)
        check((report['protocol'],report['source'],report['parent'],report['slippage_ticks'],D(report['fee_factor'])) ==
              (PLAN,REFERENCE,reference_id,ticks,1),'NEW_ID')
        joint.verify_report(report,baseline,baseline['signal_decisions'],market)
        a,b,d = (friction.audit_rounds(r,market,D(1),ticks) for r in (baseline,reference,report))
        grants,refusals,risk = inspect_grants(report,market,risk_market,ticks,clocks,d)
        cut = min((AT(r['terminal']['at']) for r in refusals.values()),
                  default=market.end.execution.bar.bar_end+grace.MINUTE)
        prefix = tail.prefix(reference,report,cut)
        base_effect = s.attribution(baseline,report,a,d,market,ticks,grants,examples)
        retry_effect = compare_retry(reference,report,b,d,market,ticks,refusals)
        stats = [timing.metrics(r,ex,market) for r in (baseline,reference,report)]
        quarters = [dict(end=plain['end'],baseline=plain['net'],retry=old['net'],capped=new['net'],
                         effect_from_retry=new['net']-old['net'],effect_from_baseline=new['net']-plain['net'])
                    for plain,old,new in zip(*(r['quarters'] for r in stats),strict=True)]
        check(sum(q['effect_from_retry'] for q in quarters)==retry_effect['delta'] and
              sum(q['effect_from_baseline'] for q in quarters)==base_effect['net_delta'] and
              stats[2]['realized']-stats[1]['realized']==sum(q['cash'] for q in retry_effect['groups'].values()) and
              stats[2]['floating']-stats[1]['floating']==sum(q['floating'] for q in retry_effect['groups'].values()), 'QUARTER_BOOK_BRIDGE')
        target = {(r['anchor'][0],r['anchor'][1],r['anchor'][2].isoformat()):r for r in base_effect['all_signals']}
        leaders = []
        top = ZERO
        for x in selected:
            key = tuple(x['anchor'])
            mapped = key[0],key[1],AT(key[2])
            books = [r.get(mapped) for r in (a,b,d)]
            totals = [r.settled if r else ZERO for r in books]
            top += totals[-1]
            leaders.append(dict(anchor=key,net_baseline=totals[0],net_retry=totals[1],net_capped=totals[2],
                                relative_from_retry=totals[2]-totals[1],observation=target[key]))
        terminal = Counter((g['terminal']['status'],g['terminal']['reason']) for g in grants.values())
        results[str(ticks)] = dict(accounts=dict(baseline=baseline_id,retry=reference_id,capped=digest),
                                   net=stats[-1]['net'],stats=stats,quarters=quarters,risk=risk,refused=list(refusals.values()),
                                   prefix=dict(before=cut,**prefix),
                                   grants=list(grants.values()),outcomes=[dict(status=k[0],reason=k[1],count=v)
                                                                          for k,v in sorted(terminal.items())],
                                   base_effect=base_effect,retry_effect=retry_effect,winners=leaders,
                                   capped_without_fixed_winners=stats[-1]['net']-top)
        print('audited',ticks,len(refusals),retry_effect['delta'],stats[-1]['net'],flush=True)
    return base.entry.store(OUTPUT,dict(protocol=PLAN,parent=REFERENCE,joint=s.fragility.SOURCE,results=results))


def study(account_digests=None):
    refs,examples,selected = protocol()
    prepared = history.prepare(market_only=True)
    originals,late,_,narrow = joint.protocol()
    source = joint.geometry(originals[1][1])
    market = s.retry.Market(prepared[0])
    clocks = joint.read_clock(source,market)
    check(all(r['same']==r['prior_rule'] for r in clocks.values()),'CLOCK_PARITY')
    waits,_,_ = joint.prove_filter(prepared,source,narrow)
    ids = {} if account_digests is None else dict(account_digests)
    if account_digests is None:
        for ticks,(_,_,digest,parent) in refs.items():
            ids[ticks] = replay(prepared,late,ticks,digest,parent,waits)
            print('replayed',ticks,ids[ticks],flush=True)
    check(ids.keys()==refs.keys() and len(set(ids.values()))==len(refs),'ACCOUNTS')
    return result(prepared,refs,examples,selected,clocks,ids)


if __name__=='__main__':
    print(study())
