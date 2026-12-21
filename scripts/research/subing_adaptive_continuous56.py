"""One JM development book across consecutive out-of-training quarters, with frozen technical decisions."""
from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256
from itertools import chain, groupby

from scripts.research import subing_adaptive_long54 as long
from scripts.research import subing_adaptive_short54 as short
from scripts.research import subing_adaptive_audit55 as audit

w = short.walk
base = w.base
PLAN = '7bec91963b9ed5acadd5d5f262a34172f8843adc013a00e7baf08e80a288bb9d'
VERSION = 'subing_adaptive56_continuous_jm15_v1'
OUTPUT = w.OUTPUT.parent/'subing-adaptive-56/continuous'
FOLDS = tuple(range(2,10))
ARMS = ('ref','A','Q')
MODES = {'control':base.management.ManagementReplay,'short':short.ManagementReplay,'long':long.Management}
AT = base.entry.AT


def check(ok, reason):
    if not ok:
        raise ValueError('CONTINUOUS56_'+reason)


def protocol():
    raw = (w.f.ROOT/'docs/research/subing-adaptive-continuous56.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN, 'PROTOCOL')
    check(tuple(w.FOLDS)==tuple(w.TERMS)==FOLDS, 'FOLDS')
    short.protocol()
    return long.protocol()


def disjoint(parts):
    result = {}
    for part in parts:
        check(result.keys().isdisjoint(part), 'OVERLAP')
        result.update(part)
    return result


def merge_execution(parts):
    check(tuple(p.sources['snapshot'] for p in parts)==tuple(w.TERMS.values()), 'EXECUTION_ORDER')
    def concat(name):
        return tuple(chain.from_iterable(getattr(p,name) for p in parts))
    def mapping(name):
        return disjoint(getattr(p,name) for p in parts)
    days = mapping('rank1_by_day')
    ordered = list(chain.from_iterable(sorted(p.rank1_by_day) for p in parts))
    check(ordered==sorted(days) and len(ordered)==483 and str(ordered[-1])=='2026-03-31', 'DAYS')
    for left,right in zip(parts,parts[1:]):
        check(left.minutes[-1].execution.bar.bar_end < right.minutes[0].execution.bar.bar_end and
              left.rank1_by_day[max(left.rank1_by_day)]==right.rank1_by_day[min(right.rank1_by_day)],
              'SEAM_OR_OUTGOING_MISSING')
    return base.inputs.JMExecutionInput(
        concat('minutes'),concat('calendar'),mapping('settlement'),mapping('turnover'),concat('turnover_packets'),
        dict(snapshot=w.payload_hash(list(w.TERMS.values())),clock='HISTORICAL_COMPLETION_PROXY'),
        mapping('physical_settlement'),mapping('physical_turnover'),days,concat('turnover_gaps'))


def join_contract(parts):
    first = parts[0].item
    frequencies, crossings = {}, {}
    for freq,stream in first['frequencies'].items():
        previous, bars, anchors = [], [], []
        for part in parts:
            item = part.item
            check((item['physical_contract'],item['product'])==(first['physical_contract'],'jm'), 'PHYSICAL')
            rows = item['frequencies'][freq]['bars']
            # Fold metadata and eligibility change, but the observed physical prefix must not.
            if previous:
                check(len(rows)>len(previous) and all(
                    dict(a,phase=b['phase'],fold_phase=b['fold_phase'])==b for a,b in zip(previous,rows)),
                    'PREFIX_'+freq)
            suffix = rows[len(previous):]
            check(not previous or all(r['phase']=='OWNED' for r in suffix), 'GAP')
            bars.extend(suffix)
            anchors.extend(item['crossings'][freq])
            previous = rows
        frequencies[freq] = dict(stream,bars=bars)
        crossings[freq] = anchors
    item = dict(first,test_through=parts[-1].item['test_through'],owned_through=parts[-1].item['owned_through'],
                frequencies=frequencies,crossings=crossings,source_identities=[p.identity for p in parts])
    return w.Physical(item)


def prepare():
    history = protocol()
    executions, markets, scales, frozen = [],defaultdict(list),[],{}
    for n in FOLDS:
        ex,tapes = w.prepare(n)
        executions.append(ex)
        for key,tape in tapes.items():
            markets[key].append(tape)
        scales.append(short.training.verdicts(n))
        for a in w.ARMS:
            parent = history[str(n)]['groups'][a]['base']['account']
            original = short.holding53.read(w.OUTPUT/'accounts',parent)
            check(original['fold']==n and original['arm']==a and original['scale']==
                  w.payload_hash([scales[-1][k] for k in sorted(scales[-1])]), 'SCALE')
            frozen[n,a] = original['signal_decisions']
    combined = merge_execution(executions)
    physical = {k:join_contract(v) for k,v in markets.items()}
    return combined,physical,disjoint(scales),frozen


def scope():
    return [(a,m,c) for a in ARMS for m in ('control','short') for c in w.f.PROFILES]+[('ref','long','base')]


class Replay(base.Replay):
    def _inputs(self, window):
        return self.source,{name:t.identity for name,t in self.physical.items()}

    def _physical(self, window, path):
        return self.physical[path]

    def __init__(self, prepared, arm, mode, cost):
        check((arm,mode,cost) in scope(), 'ARM')
        ex,self.physical,scales,frozen = prepared
        self.source = ex.sources['snapshot']
        super().__init__(dict(window='2024Q2_2026Q1_JM15'),ex,cost,'timed',require_p9_handover=True)
        check(len(self.rows)==806 and list(self.rows)==sorted(self.rows), 'ORDER')
        if arm=='Q':
            from scripts.research import subing_adaptive_quartile56 as quartile
            models = {k:quartile.CrossTape(t.rows['15m'],contract=k,frequency='15m')
                      for k,(t,_) in self.segments.items()}
            scales = {(x['contract'],'15m',at):models[x['contract']].evaluate(self.crosses[at])
                      for at,x in self.rows.items()}
            self.rows = {at:w.f.apply_rules(x,self.crosses[at],scale=scales[x['contract'],'15m',at])
                         for at,x in self.rows.items()}
            self.withheld = []
            entry_id = quartile.PLAN
        else:
            self.rows,self.withheld = w.signals(self.rows,self.crosses,scales,short.training.POLICY,arm)
            check(short._wire(list(self.rows.values()))==list(chain.from_iterable(frozen[n,arm] for n in FOLDS)),
                  'SIGNAL_PARITY')
            entry_id = w.PLAN
        self.signal_hash = w.payload_hash(list(self.rows.values()))
        self.scale_hash = w.payload_hash([scales[k] for k in sorted(scales)])
        self.arm,self.mode = arm,mode
        if mode!='control':
            self.managers = {k:MODES[mode]('jm',k,m.sessions,require_p9_handover=True)
                             for k,m in self.managers.items()}
        manager_id = {'control':w.PLAN,'short':short.PLAN,'long':long.PLAN}[mode]
        self.policy = ':'.join((VERSION,PLAN,arm,entry_id,mode,manager_id))
        old = self.book
        run_id = w.payload_hash((old.run_id,self.policy,self.signal_hash,self.scale_hash))
        self.book = type(old)(run_id,old.policy,calendar=old.calendar)


def account(prepared, arm, mode, cost):
    run = Replay(prepared,arm,mode,cost).drive()
    r = audited_report(run)
    digest = base.entry.store(OUTPUT/'accounts',r).stem
    row = short.holding53.read(OUTPUT/'accounts',digest)
    summary = w.inspect(row,next(x for x in reversed(prepared[0].minutes) if x.active_rank1))
    print(arm,mode,cost,digest,summary['closed']['closed'],summary['net'],flush=True)
    return digest


def audited_report(run):
    r = base.audit(run)
    for a in r['attempts']:
        if 'stop' in a:
            freq = run.opening_cross(a['at'])['frequency']
            _, candle = run.segments[a['contract']][0].pair(freq,a['at'])
            check(a['stop']==D(candle['ema'])+(15 if a['side']=='SHORT' else -15), 'P6')
    book = run.book
    r.update(protocol=PLAN,arm=run.arm,mode=run.mode,scale=run.scale_hash,withheld=run.withheld,
             signal_decisions=list(run.rows.values()),positions=[asdict(x) for x in book.positions.values()],
             pending=[asdict(x) for x in (*book.pending_opens.values(),*book.pending_exits.values())])
    return r


def study(selected):
    prepared = prepare()
    return {key:account(prepared,*key) for key in selected}


def rounds(r):
    ledger = short.holding53.Ledger(r)
    result = {}
    for v in ledger.rounds.values():
        k = v.contract,v.side,v.signal_at
        check(k not in result,'DUPLICATE_ROUND')
        result[k] = short.fill_semantics([v.opening,*v.exits],ledger)
    return result


def compare_paths(old, new):
    before = disjoint(rounds(r) for r in old)
    after = rounds(new)
    return [dict(contract=k[0],side=k[1],signal=k[2],kind='ADDED' if k not in before else
                 'REMOVED' if k not in after else 'CHANGED',before=before.get(k),after=after.get(k))
            for k in sorted(before.keys()|after.keys()) if before.get(k)!=after.get(k)]


def equity_path(r,ex):
    cash = peak = D(1_000_000)
    worst, relative = D(0), D(0)
    fills = {(x['contract'],AT(x['fill_at'])):x for x in r['fills']}
    days = {AT(x['at']):x for x in r['daily']}
    check(len(fills)==len(r['fills']) and len(days)==len(r['daily'])==len(ex.rank1_by_day), 'LENGTH')
    held, quantity = None,0
    for at, batch in groupby(ex.minutes,key=lambda x:x.execution.bar.bar_end):
        rows = tuple(batch)
        active, = (x for x in rows if x.active_rank1)
        bar = active.execution.bar
        physical = {m.execution.bar.physical_contract:m for m in rows}
        check(len(physical)==len(rows), 'DUPLICATE_QUOTE')
        for m in sorted(rows,key=lambda x:x.active_rank1):
            name = m.execution.bar.physical_contract
            if leg:=fills.pop((name,at),None):
                cash += D(leg['gross'])-D(leg['fee'])
                if leg['action']=='OPEN':
                    check(not quantity and m.active_rank1,'REENTRY')
                    held,quantity = leg,leg['quantity']
                else:
                    check(held and held['contract']==name and 0<leg['quantity']<=quantity,'EXIT')
                    quantity -= leg['quantity']
        check(not quantity or held['contract'] in physical, 'OUTGOING_MARK')
        name = held['contract'] if quantity else bar.physical_contract
        mark = physical[name].execution
        units = (quantity*mark.facts.multiplier*(1 if held['side']=='LONG' else -1)) if quantity else 0
        opening = D(held['price']) if quantity else 0
        equity = cash+(mark.bar.close-opening)*units
        peak = max(peak,equity)
        worst = max(worst,peak-equity)
        relative = max(relative,(peak-equity)/peak)
        if day:=days.pop(at,None):
            settlement = ex.physical_settlement[name,bar.trading_day]
            check(str(bar.trading_day)==day['day'] and D(day['cash'])==cash and
                  D(day['settlement'])==settlement and D(day['equity'])==cash+(settlement-opening)*units and
                  D(day['close_equity'])==equity and day['open_quantity']==quantity, 'EQUITY')
    check(not days and not fills and worst==D(r['minute_drawdown']), 'DRAWDOWN')
    return relative


def quarterly(r,ends):
    rows = []
    previous = D(1_000_000)
    for day in r['daily']:
        if day['day'] in ends:
            value = D(day['equity'])
            rows.append(dict(end=day['day'],net=value-previous,lots=day['open_quantity']))
            previous = value
    check([q['end'] for q in rows]==ends and sum(x['net'] for x in rows)==D(r['settled_net']), 'QUARTERS')
    return rows


def evaluate(ids):
    from scripts.research import subing_adaptive_cost52 as cost52
    check(set(ids)==set(scope()) and len(set(ids.values()))==len(scope()), 'MATRIX')
    controls = protocol()
    short_groups = {(g['fold'],g['arm'],g['cost']):g['candidate'] for g in audit.protocol()}
    ex,physical,_,_ = prepare()
    identities = {name:t.identity for name,t in physical.items()}
    minutes = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in ex.minutes}
    end = next(m for m in reversed(ex.minutes) if m.active_rank1)
    ends = [w.tapes.load_fold(n)['test_days'][-1] for n in FOLDS]
    rows, anchors, runs = [],{},set()
    for arm,mode,cost in scope():
        digest = ids[arm,mode,cost]
        r = short.holding53.read(OUTPUT/'accounts',digest)
        check((r['protocol'],r['arm'],r['mode'],r['costs'],r['terms'],r['minute_count'])==
              (PLAN,arm,mode,cost,ex.sources['snapshot'],len(minutes)) and r['run_id'] not in runs and
              r['version'].startswith(VERSION+':'+PLAN+':') and r['factors']==identities and
              [d['day'] for d in r['daily']]==list(map(str,sorted(ex.rank1_by_day))), 'SCOPE')
        runs.add(r['run_id'])
        check(len(r['signal_decisions'])==806 and w.payload_hash(r['signal_decisions'])==r['signals'] and
              anchors.setdefault(arm,(r['signals'],r['scale']))==(r['signals'],r['scale']), 'DECISIONS')
        source = w.payload_hash([(x['contract'],x['at'],x['source'],x['side']) for x in r['signal_decisions']])
        check(anchors.setdefault('physical',source)==source,'UNDERLYING')
        metrics = w.inspect(r,end)
        cost52.trace(r,minutes,end,ex.settlement[end.execution.bar.trading_day])
        relative = equity_path(r,ex)
        values = sorted(D(x['net']) for x in r['closed'])
        previous = None
        if arm in w.ARMS and mode!='long':
            folder = short.OUTPUT if mode=='short' else w.OUTPUT
            parents = [short_groups[n,arm,cost] if mode=='short' else
                       controls[str(n)]['groups'][arm][cost]['account'] for n in FOLDS]
            old = [short.holding53.read(folder/'accounts',p) for p in parents]
            check(list(chain.from_iterable(o['signal_decisions'] for o in old))==r['signal_decisions'],
                  'QUARTER_SIGNALS')
            previous = dict(accounts=parents, changes=compare_paths(old,r),
                            delta=metrics['net']-sum(D(o['settled_net']) for o in old))
        management = None
        if mode!='control':
            standard = short.holding53.read(OUTPUT/'accounts',ids[arm,'control',cost])
            management = dict(changes=compare_paths([standard],r),delta=metrics['net']-D(standard['settled_net']))
        rows.append(dict(arm=arm,mode=mode,cost=cost,account=digest,relative_dd=relative,quarters=quarterly(r,ends),
                         best=max(values,default=None),without_best=sum(values[:-1],D(0)) if values else None,
                         geometry=Counter(x['geometry'] for x in r['signal_decisions']),
                         quarterly_reference=previous,management_reference=management,**metrics))
    return base.entry.store(OUTPUT,dict(protocol=PLAN,version=VERSION,groups=rows,terms=list(w.TERMS.values()),
                                       folds=list(w.FOLDS.values()),independent_score=None))


if __name__ == '__main__':
    print(evaluate(study(scope())))
