"""Paired 13-quarter replay of one predeclared geometry change under two execution contexts."""
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path

from scripts.research import subing_adaptive_joint62 as joint
from scripts.research import subing_original_separation62 as original
from scripts.research import subing_adaptive_percentile63 as width

h, grid, w = joint.history, joint.friction, joint.w
read, store, wire = h.d.read, h.base.entry.store, h.c.short._wire
PLAN = '3c6af6f89e36e85867fc86cf1fa8c6cb467ea5ec858e1af40f54263b988f8c1d'
PARENT = 'ef10eb6a0de005b9a901eab8648fad2053ada45e5f9c59cef799e2e8dd9ee19a'
MARKET = '4e7948f9582bd9029d697a20443226c77123ab6a1733fec99fd3366fcbe7169c'
OUTPUT = grid.ROOT/'output/subing-adaptive-63/width'
MODES = ('plain','joint')
COSTS = (1,2)


@dataclass(frozen=True)
class Trial:
    root: Path
    plan: str
    label: str
    policy: str
    model: str
    column: str


WIDTH = Trial(OUTPUT, PLAN, 'percentile63', width.POLICY, width.PLAN, 'percentile')


def require(ok, reason):
    if not ok:
        raise ValueError('WIDTH63_'+reason)


def protocol():
    for name, digest in [('width',PLAN),('percentile',width.PLAN)]:
        raw = (grid.ROOT/f'docs/research/subing-adaptive-{name}63.md').read_bytes()
        require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==digest,'PLAN')
    source = read(joint.OUTPUT,PARENT)
    require(source['protocol']==joint.PLAN and source['equivalent'] and not source['mismatches'] and
            source['sources']==[joint.BOUNDARY,joint.BOX_VOLUME],'PARENT')
    return source


def validate_row(old, new, rule):
    require(all(old[k]==new[k] for k in ('at','contract','source','side','range_exit','range_reason','higher')) and
            (old['contract'],old['side'],old['at'],old['source'])==
            (rule['contract'],rule['side'],joint.AT(rule['at']),rule['source']),'SIGNAL_ID')
    if rule['action']=='DO_NOT_OPEN':
        require(new['action']==old['action']==rule['action'] and new['reason']==old['reason']==rule['reason'],'VETO')
    if old['action'].startswith('OPEN_'):
        require(new['action']==old['action'],'NESTING')
    if new['action'].startswith('OPEN_'):
        require(new['action']=='OPEN_'+new['side'] and rule['gap']=='D3' and
                new['range_reason']=='P17_RANGE_EXIT_CONFIRMED','OPENING')


def freeze(run, waits, *, model=width.PercentileTape, trial=WIDTH):
    strict = read(original.OUTPUT,original.SEALED)['rows']
    models = {k:model(t.rows['15m'],contract=k,frequency='15m') for k,(t,_) in run.segments.items()}
    signals, scales = {}, {}
    for (at, old), rule in zip(run.rows.items(),strict,strict=True):
        k, cross = old['contract'],run.crosses[at]
        raw = run.segments[k][0].judge(cross)
        scale = models[k].evaluate(cross)
        require(scale['policy']==trial.policy and scale['verdict'] in ('NEAR','FAR'),'SCALE')
        new = w.f.apply_rules(raw,cross,scale=scale)
        validate_row(old,new,rule)
        signals[at] = new
        scales[k,'15m',at] = scale
    decisions = dict(plain=signals,joint=joint.filt.filtered(signals,waits))
    digest = w.payload_hash([scales[k] for k in sorted(scales)])
    proof = store(trial.root,dict(protocol=trial.plan,market=original.SEALED,model=trial.model,scale=digest,
                              rows={k:list(rows.values()) for k,rows in decisions.items()})).stem
    return decisions,digest,proof


def setup(freeze_signals=freeze):
    source = protocol()
    prepared = h.prepare(market_only=True)
    market = grid.retry.Market(prepared[0])
    refs,late,_,narrow = joint.protocol()
    baseline = joint.geometry(refs[1][1])
    clocks = joint.read_clock(baseline,market)
    require(wire(list(clocks.values()))==source['clocks'],'CLOCKS')
    waits, filtered, _ = joint.prove_filter(prepared,baseline,narrow)
    run = h.Replay(prepared,'rank59','base',late)
    require(not run.book.tape and run.book.run_id==refs[1][1]['run_id'] and
            wire(list(run.rows.values()))==refs[1][1]['signal_decisions'],'BASE')
    decisions,scale,proof = freeze_signals(run,waits)
    previous = {}
    for ticks in COSTS:
        base, old = refs[ticks]
        controls = source['results'][str(ticks)]['accounts']
        digest = controls['joint']['account']
        pair = read(joint.OUTPUT/'accounts',digest)
        require(controls['original']['account']==base and pair['parent']==old['run_id'] and
                pair['protocol']==joint.PLAN and pair['slippage_ticks']==ticks and
                pair['signal_decisions']==wire(list(filtered.values())),'CONTROL')
        previous['plain',ticks] = base,old
        previous['joint',ticks] = digest,pair
    return prepared,market,late,previous,decisions,scale,proof


def replay(prepared, late, mode, ticks, parent, rows, scale, proof, *, trial=WIDTH):
    require(mode in MODES and ticks in COSTS,'COST')
    run = h.Replay(prepared,'rank59','base',late)
    run.rows,run.scale_hash = dict(rows),scale
    run.signal_hash = w.payload_hash(list(rows.values()))
    run.profile = grid.key(D(1),ticks)
    run.arm = trial.label+'_'+mode
    run.policy = ':'.join((trial.plan,trial.policy,trial.model,run.arm,h.c.short.PLAN,joint.PLAN))
    old = run.book
    uid = w.payload_hash((old.run_id,run.policy,parent,run.profile,run.signal_hash,scale,proof))
    factory = joint.boundary.Account if mode=='joint' else type(old)
    run.book = factory(uid,replace(old.policy,slippage_ticks=ticks),calendar=old.calendar)
    body = h.c.audited_report(run.drive())
    body.update(protocol=trial.plan,parent=parent,proof=proof,fee_factor=D(1),slippage_ticks=ticks)
    return store(trial.root/'accounts',body).stem


def run_accounts(context, *, trial=WIDTH):
    prepared,_,late,previous,decisions,scale,proof = context
    ids = {}
    print('signal seal',proof,flush=True)
    for mode in MODES:
        for ticks in COSTS:
            ids[mode,ticks] = replay(prepared,late,mode,ticks,previous[mode,ticks][0],decisions[mode],scale,proof,trial=trial)
            print(mode,ticks,ids[mode,ticks],flush=True)
    return ids


def quarter_deltas(before, after):
    require(len(before)==len(after)==13,'QUARTERS')
    values, years = [], defaultdict(D)
    for a,b in zip(before,after,strict=True):
        require(a['end']==b['end'],'QUARTER_END')
        value = D(b['net'])-D(a['net'])
        years[a['end'][:4]] += value
        values.append(value)
    require(list(years)==['2023','2024','2025','2026'],'YEARS')
    total = sum(values)
    return dict(deltas=values,improved=sum(x>0 for x in values),early=sum(values[:5]),late=sum(values[5:]),
                without_best_quarter=total-max(values),without_year={k:total-v for k,v in years.items()})


def contribution(old, fresh, added):
    if added:
        require(old is None,'OLD_ROUND')
        return 'DIRECT' if fresh else 'UNFILLED'
    if old and fresh:
        if old.shape==fresh.shape:
            require(old.realized==fresh.realized and old.floating==fresh.floating,'MATCHED_PATH')
            return 'SAME'
        return 'CHANGED'
    return 'LOST' if old else 'UNLOCKED' if fresh else 'NEITHER'


def paired(accounts, rounds, market, ticks):
    old,new = accounts
    earlier,later = rounds
    snapshots = [grid.snapshot(r) for r in accounts]
    first,second = [snap[0].keys() for snap in snapshots]
    require(first<=second and earlier.keys()<=first and later.keys()<=second,'SET')
    details = []
    for key in sorted(second,key=lambda k:k[2]):
        a,b = earlier.get(key),later.get(key)
        kind = contribution(a,b,key not in first)
        def state(item,snapshot):
            if item:
                return 'FILLED'
            if key not in snapshot[0]:
                return 'NO_SIGNAL'
            return grid.no_attempt_reason(key,snapshot,market,ticks,ticks)[0]
        before,after = state(a,snapshots[0]),state(b,snapshots[1])
        cash = (b.realized if b else D(0))-(a.realized if a else D(0))
        floating = (b.floating if b else D(0))-(a.floating if a else D(0))
        details.append(dict(key=key,kind=kind,before=before,after=after,cash=cash,floating=floating,
                            delta=cash+floating,old=a.shape if a else None,new=b.shape if b else None))
    net = D(new['settled_net'])-D(old['settled_net'])
    require(sum(x['delta'] for x in details)==net and sum(x['cash'] for x in details)==
            D(new['daily'][-1]['cash'])-D(old['daily'][-1]['cash']),'ATTRIBUTION')
    added = [r for r in details if r['before']=='NO_SIGNAL']
    direct = sum((x['delta'] for x in added),D(0))
    def summary(group):
        return dict(count=len(group),net=sum((x['delta'] for x in group),D(0)))
    return dict(delta=net,direct=direct,other=net-direct,added=len(added),results=Counter(r['after'] for r in added),
                by_kind=original.split(details,'kind',summary),
                by_side={side:summary([x for x in added if x['key'][1]==side]) for side in ('LONG','SHORT')},
                paths=details)


def audit(context,ids):
    prepared,market,_,previous,decisions,scale,proof = context
    sealed = read(OUTPUT,proof)
    independent = read(width.OUTPUT,MARKET)
    require(independent['protocol']==width.PLAN and independent['snapshot']==prepared[0].sources and
            independent['scale_hash']==scale and independent['signal_hash']==w.payload_hash(sealed['rows']['plain'])
            and [x['technical'] for x in independent['rows']]==sealed['rows']['plain'],'MARKET_PARITY')
    results = audit_pairs(context,ids,WIDTH)
    return store(OUTPUT,dict(protocol=PLAN,signals=proof,source=PARENT,geometry=width.PLAN,market=MARKET,
                 terms=prepared[0].sources,results=results,original_score=None))


def audit_pairs(context,ids,trial):
    prepared,market,_,previous,decisions,scale,proof = context
    sealed = read(trial.root,proof)
    require(sealed['protocol']==trial.plan and sealed['scale']==scale and
            sealed['rows']==wire({k:list(r.values()) for k,r in decisions.items()}),'SEAL')
    require(set(ids)==set(previous) and len(set(ids.values()))==4,'MATRIX')
    source = protocol()
    results, books = {}, set()
    for (mode,ticks),(parent_id,old) in previous.items():
        digest = ids[mode,ticks]
        new = read(trial.root/'accounts',digest)
        require((new['protocol'],new['parent'],new['arm'],new['proof'],new['scale'],new['slippage_ticks'],
                 D(new['fee_factor']))==(trial.plan,parent_id,trial.label+'_'+mode,proof,scale,ticks,1),'ACCOUNT')
        reports = old,new
        states, rounds = [], []
        for i,report in enumerate(reports):
            require(report['run_id'] not in books,'DUPLICATE_BOOK')
            books.add(report['run_id'])
            expected = sealed['rows'][mode] if i else old['signal_decisions']
            joint.verify_report(report,dict(old,scale=scale) if i else old,expected,market)
            paths = grid.audit_rounds(report,market,D(1),ticks)
            if mode=='joint':
                joint.boundary.boundary_check(report,market,paths)
            stats = joint.timing.metrics(report,prepared[0],market)
            if not i:
                arm = 'original' if mode=='plain' else 'joint'
                require(dict(account=parent_id,**wire(stats))==source['results'][str(ticks)]['accounts'][arm],'PREVIOUS')
            profits = [D(x['net']) for x in report['closed']]
            states.append(dict(account=digest if i else parent_id,**stats,filled=len(paths),
                profitable_quarters=sum(x['net']>0 for x in stats['quarters']),
                closed_without_best=sum(profits)-max(profits) if profits else None))
            rounds.append(paths)
        changes = paired(reports,rounds,market,ticks)
        quarters = quarter_deltas(*(r['quarters'] for r in states))
        require(changes['delta']==sum(quarters['deltas']),'QUARTER_BRIDGE')
        results[f'{mode}_{ticks}'] = {'median':states[0],trial.column:states[1],'changes':changes,'quarters':quarters}
    return results


def study(ids=None):
    context = setup()
    return audit(context,run_accounts(context) if ids is None else ids)


if __name__=='__main__':
    print(study())
