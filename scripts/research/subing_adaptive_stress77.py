"""Restart-verified asymmetric execution on the frozen 76 long-only comparison."""
from dataclasses import asdict, replace
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_legs66 as legs
from scripts.research import subing_adaptive_trend76 as trend

chain = trend.chain
read, store, wire, digest, AT = trend.read, trend.store, trend.wire, trend.digest, trend.AT
PLAN = 'dbeab8d2221cfd2a79488736c1d65e0ad336755da3435c16f60f7d90b6ceb09d'
VERSION = 'subing_jm15_rank59_long_asymmetric_slippage_v1'
OUTPUT = chain.ROOT/'output/subing-adaptive-77/stress'
ARMS = ('base','long')
MIXED = ((2,1),(1,2))
CORNERS = legs.SPLITS
MIXED_PINS = {
    ('base',(2,1)):'e0a37353b9816ae2f63b25abc0dded7d395124b0dc4fd897a0aaa0c006bea223',
    ('base',(1,2)):'99f78c6224b90afe0cc22f2b149450c3b7cf99aafb4eed3f9c9a44884d50289f',
    ('long',(2,1)):'c70b2cc6a4aed8ad54218e2b58166cbfd22844b57a23bdbf695c8c84ec00b38b',
    ('long',(1,2)):'e15b036ebbfd77fc7bfd417581045d3a8d154452226bca78218bacada81a8c77',
}
SUMMARY = '9ed8e7d56b2f8a194f659bd02774b9d2495c4630d1b668efa6f5c2171b14deca'
ZERO = D(0)


def require(ok, reason):
    if not ok:
        raise ValueError('STRESS77_'+reason)


class SplitAccount(chain.base.p9.Account):
    """P9 with the 66 two-leg price calculation, without the 61 boundary filter."""
    estimate = legs.Account.estimate

    def __post_init__(self):
        super().__post_init__()
        require(isinstance(self.policy,legs.Policy),'LEG_POLICY')
        self._exit_policy = replace(self.policy,slippage_ticks=self.policy.exit_ticks)

    def _try_close(self, row, received):
        if row.execution.bar.physical_contract not in self.pending_exits:
            return super()._try_close(row,received)
        opening_policy = self.policy
        self.policy = self._exit_policy
        try:
            return super()._try_close(row,received)
        finally:
            self.policy = opening_policy


def protocol():
    raw = (chain.ROOT/'docs/research/subing-adaptive-stress77.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    trend.protocol()
    design = read(trend.OUTPUT/'design',trend.DESIGN)
    require(design['base']==trend.prior.RANK and design['source'] and design['signals']['long'],'DESIGN')
    return design


def references():
    result = {}
    for t in (1,2):
        base_pin = chain.PINS[chain.PROBE,t]
        base = read(chain.OUTPUT/'accounts',base_pin)
        chain.verify(chain.PROBE,t,base)
        require(base['proof']==trend.prior.RANK and base['fee_factor']=='1','BASELINE')
        result['base',t] = base_pin,base
        result['long',t] = trend.load('long',t,base)
    for arm in ARMS:
        low,high = [result[arm,t][1] for t in (1,2)]
        require(all(low[k]==high[k] for k in ('signals','scale','signal_decisions','terms','factors',
                'minute_count','management_policy','proof','window','lane','mode','fee_factor')),'REFERENCE_ALIGN')
    return result


def make_runner(prepared, arm, coords, reference):
    entry,exit_ = coords
    require(arm in ARMS and coords in CORNERS,'CASE')
    pin,parent = reference
    if arm=='base':
        proof = parent['proof']
        frozen = read(chain.OUTPUT/'signals',proof)
        rows = {AT(r['at']):dict(r,at=AT(r['at']),confirmed_at=AT(r['confirmed_at'])) for r in frozen['rows']}
        runner = chain.Chain(prepared,chain.PROBE,entry,(rows,frozen['scale'],proof))
    else:
        runner = trend.Replay(prepared,'long',entry,trend.bundle('long'))
    old = runner.book
    require(not old.tape and not old.positions and not old.fills and not runner.attempts and
            (runner.signal_hash,runner.scale_hash,wire(list(runner.rows.values()))) ==
            (parent['signals'],parent['scale'],parent['signal_decisions']) and runner.proof==parent['proof'],
            'PRE_REPLAY')
    runner.profile = f'entry{entry}_exit{exit_}'
    runner.policy += ':'+VERSION+':'+PLAN
    runner.stress_arm = arm
    run_id = digest((old.run_id,runner.policy,pin,coords))
    runner.book = SplitAccount(run_id,legs.Policy(**dict(asdict(old.policy),
        slippage_ticks=entry,exit_ticks=exit_)),calendar=old.calendar)
    return runner


def record(run, coords, parent):
    book = run.book
    restored = SplitAccount(book.run_id,book.policy,calendar=book.calendar)
    journal = chain.base.journal
    offset,commands = 0,[]
    for cmd in book.tape:
        if isinstance(cmd,legs.MinuteBatch):
            exact = run.minutes[offset:offset+len(cmd.rows)]
            require(cmd.rows==exact,'MINUTE_SOURCE')
            restored.apply(legs.MinuteBatch(exact))
            offset += len(exact)
        else:
            data = journal.record(cmd)
            restored.apply(journal._command(data))
            commands.append(dict(after=offset,command=data))
    projection = journal.projection(book)
    require(offset==len(run.minutes)==270720 and journal.projection(restored)==projection
            and restored.fills==book.fills and restored.order_events==book.order_events
            and restored.daily==book.daily and restored.policy==book.policy,'RESTART')
    fills = {f.fill_id:f for f in book.fills}
    closed = [dict(contract=r.contract,entry=fills[r.fill_ids[0]].fill_at,side=fills[r.fill_ids[0]].side,
                   exit=r.closed_at,net=r.gross-r.fees,legs=r.fill_ids) for r in book.closed_rounds]
    return dict(protocol=PLAN,parent=parent,design=trend.DESIGN,proof=run.proof,management_policy=chain.management.POLICY,
        entry_ticks=coords[0],exit_ticks=coords[1],fee_factor=D(1),window=run.window,terms=run.archives[0],
        factors=run.archives[1],version=run.policy,run_id=book.run_id,scale=run.scale_hash,signals=run.signal_hash,
        arm=run.stress_arm,mode=run.mode,withheld=run.withheld,signal_decisions=list(run.rows.values()),
        switches=run.switches,lane=run.lane,costs=run.profile,minute_count=offset,
        fees=sum((f.fee for f in book.fills),ZERO),gross=sum((f.gross for f in book.fills),ZERO),
        settled_net=run.daily[-1]['equity']-book.policy.initial_cash,minute_drawdown=run.dd,
        closed=closed,pending_orders=len(book.pending_opens)+len(book.pending_exits),
        ending_lots=sum(p.quantity for p in book.positions.values()),attempts=run.attempts,
        management=run.managed,daily=run.daily,projections=projection,ledger_commands=commands,
        fills=[asdict(f) for f in book.fills],order_events=[asdict(ev) for ev in book.order_events],
        positions=[asdict(p) for p in book.positions.values()],
        pending=[asdict(p) for p in (*book.pending_opens.values(),*book.pending_exits.values())])


def run_mixed(prepared,refs,output=OUTPUT):
    protocol()
    result = {}
    for arm in ARMS:
        for coords in MIXED:
            entry,_ = coords
            ref = refs[arm,entry]
            runner = make_runner(prepared,arm,coords,ref).drive()
            body = record(runner,coords,ref[0])
            pin = store(output/'accounts',body).stem
            result[arm,coords] = pin
            print(arm,legs.name(coords),pin,body['settled_net'],flush=True)
    return result


def verify_book(report, reference, arm, coords, market, risk_market):
    parent_pin,parent = reference
    entry,exit_ = coords
    if entry!=exit_:
        require((report['protocol'],report['design'],report['parent'],report['arm'],report['entry_ticks'],
                 report['exit_ticks'],D(report['fee_factor']))==(PLAN,trend.DESIGN,parent_pin,arm,entry,exit_,1)
                and report['run_id']!=parent['run_id'],'MIXED_IDENTITY')
    require(all(report[k]==parent[k] for k in ('signals','signal_decisions','scale','proof','terms','factors','window',
                  'lane','fee_factor','minute_count','management_policy','mode'))
            and report['signals']==digest(report['signal_decisions']) and not report['withheld'],'PAIR_INPUT')
    rounds = legs.audit_rounds(report,market,coords)
    clocks = chain.check_clocks(report,market,rounds)
    sizes = legs.check_plans(report,market,coords)
    proof = chain.pause.audit(report,risk_market,coords=coords)
    risk = legs.frag.recognize_risk(report,rounds)
    require(len(risk['halts'])==len(proof['halts']) and len(risk['recoveries'])==len(proof['reviews']),
            'RISK_PROJECTION')
    return rounds,dict(first_executable=clocks,plans=sizes,filled=len(rounds),pauses=len(proof['halts']),
                       verified_recovery_reviews=len(proof['reviews']),pause_proof=digest(proof))


def eligible(report):
    return {(r['contract'],r['side'],AT(r['at'])) for r in report['signal_decisions'] if r['action'].startswith('OPEN_')}


def changes(left,right,old,new):
    """Bridge full native paths by common technical anchor; never reconstruct new fills."""
    before,after = eligible(left),eligible(right)
    require(after<=before and old.keys()<=before and new.keys()<=after,'SIGNAL_PATH')
    rows = []
    for k in sorted(before,key=lambda k:k[2]):
        a,b = old.get(k),new.get(k)
        kind = ('REMOVED_SIGNAL' if k not in after else 'LOST_COMMON_ROUND' if a and not b else
                'UNLOCKED_COMMON_ROUND' if b and not a else 'UNFILLED_BOTH' if not (a or b) else
                'COMMON_SAME_PATH' if a.shape==b.shape else 'COMMON_CHANGED_PATH')
        impact = legs.frag.difference(legs.frag.economics(a),legs.frag.economics(b))
        rows.append(dict(key=k,kind=kind,**impact))
    totals = {field:sum((r[field] for r in rows),ZERO) for field in ('net','cash','settlement_mark')}
    require(totals['net']==D(right['settled_net'])-D(left['settled_net'])
            and totals['cash']==D(right['daily'][-1]['cash'])-D(left['daily'][-1]['cash'])
            and totals['net']==totals['cash']+totals['settlement_mark'],'NET_PATH')
    best = max((r for r in rows if r['net']>0),key=lambda r:r['net'],default=None)
    worst = min((r for r in rows if r['net']<0),key=lambda r:r['net'],default=None)
    groups = {}
    for row in rows:
        group = groups.setdefault(row['kind'],dict(count=0,net=ZERO))
        group['count']+=1
        group['net']+=row['net']
    return dict(**totals,groups=groups,best=best,worst=worst,
                without_best=totals['net']-(best['net'] if best else ZERO),rows=rows)


def factorial(metrics):
    result = {field:legs.effects([metrics[legs.name(c)][field] for c in CORNERS])
              for field in ('net','realized','floating','fees')}
    quarters = []
    for group in zip(*(metrics[legs.name(c)]['quarters'] for c in CORNERS),strict=True):
        require(len({r['end'] for r in group})==1,'QUARTER_ID')
        quarters.append(dict(end=group[0]['end'],**legs.effects([r['net'] for r in group])))
    for part,total in result['net'].items():
        require(total==result['realized'][part]+result['floating'][part]==sum(q[part] for q in quarters),
                'FACTORIAL_BALANCE')
    return dict(**result,quarters=quarters)


def analyze(prepared,refs,mixed,output=OUTPUT):
    protocol()
    require(set(mixed)=={(arm,c) for arm in ARMS for c in MIXED} and len(set(mixed.values()))==4,'RUNS')
    ex = prepared[0]
    market = chain.grid.retry.Market(ex)
    risk_market = chain.pause.s57.Market(ex)
    metrics, paths, reports, components,edges = {},{},{},{},{}
    for arm in ARMS:
        stats,audits,accounts = {},{},{}
        for coords in CORNERS:
            entry,exit_ = coords
            parent = refs[arm,entry]
            if entry==exit_:
                pin,report = parent
            else:
                pin = mixed[arm,coords]
                report = read(output/'accounts',pin)
            key = legs.name(coords)
            audited, checks = verify_book(report,parent,arm,coords,market,risk_market)
            audits[key],accounts[key] = audited,report
            stats[key] = dict(account=pin,**checks,**chain.timing.metrics(report,ex,market))
            print('checked',arm,key,len(audited),report['settled_net'],flush=True)
        metrics[arm],paths[arm],reports[arm] = stats,audits,accounts
        components[arm] = factorial(stats)
        edges[arm] = {}
        for a,b in (('1/1','2/1'),('1/1','1/2'),('2/1','2/2'),('1/2','2/2'),('1/1','2/2')):
            impact = changes(accounts[a],accounts[b],audits[a],audits[b])
            edge = {k:impact[k] for k in ('net','cash','settlement_mark','groups','best','worst','without_best')}
            if (a,b) in (('1/1','1/2'),('2/1','2/2')):
                delayed = legs.matched_delay(accounts[a],accounts[b],audits[a],audits[b],market)
                edge['matched_exit_delays'] = {k:v for k,v in delayed.items() if k!='events'}
            edges[arm][a+'→'+b] = edge
    advantage,metrics_advantage = {},{}
    for coords in CORNERS:
        key = legs.name(coords)
        compare = changes(reports['base'][key],reports['long'][key],paths['base'][key],paths['long'][key])
        a,b = (metrics[arm][key] for arm in ARMS)
        quarters = []
        for x,y in zip(a['quarters'],b['quarters'],strict=True):
            require(x['end']==y['end'],'PAIR_QUARTER')
            quarters.append(dict(end=x['end'],net=y['net']-x['net']))
        require(sum(q['net'] for q in quarters)==compare['net'],'PAIR_NET')
        stats = {x:b[x]-a[x] for x in ('net','realized','floating','fees')}
        stats['quarters'] = quarters
        difference = {k:compare[k] for k in ('net','cash','settlement_mark','groups','best','worst','without_best','rows')}
        best_quarter = max(quarters,key=lambda q:q['net'])
        difference.update(quarters=quarters,best_quarter=best_quarter,without_best_quarter=compare['net']-best_quarter['net'])
        advantage[key],metrics_advantage[key] = difference,stats
    increment = factorial(metrics_advantage)
    for k,v in increment['net'].items():
        require(v==components['long']['net'][k]-components['base']['net'][k],'ADVANTAGE_FACTORIAL')
    return store(output,dict(protocol=PLAN,design=trend.DESIGN,accounts=metrics,cost_effects=components,
        edges=edges,advantage=advantage,advantage_cost_effects=increment)).stem


def study(output=OUTPUT, *, rerun=True):
    refs = references()
    prepared = chain.h.prepare(market_only=True)
    mixed = run_mixed(prepared,refs,output) if rerun else MIXED_PINS
    require(mixed==MIXED_PINS,'ACCOUNT_REPLICATION')
    pin = analyze(prepared,refs,mixed,output)
    require(pin==SUMMARY,'SUMMARY_REPLICATION')
    return pin


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--readback',action='store_true')
    args = parser.parse_args()
    print(study(rerun=not args.readback))
