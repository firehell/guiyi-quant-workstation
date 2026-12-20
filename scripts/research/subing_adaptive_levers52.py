"""One-at-a-time full account simulations for the two previously joint cost stresses."""
from decimal import Decimal as D
from hashlib import sha256
from statistics import mean

from scripts.research import subing_adaptive_walk51 as w
from scripts.research import subing_adaptive_training51 as training
from scripts.research.subing_adaptive_report51 import MATRIX

PLAN = '9085b2bc904a028f08028b92cc365090f826707152d52fc2c2dd6056c4109bbd'
OUTPUT = w.f.ROOT/'output/subing-adaptive-52/levers'
LEVELS = ('medium','high')
PROFILES = {'fee15': (D('1.5'),1), 'tick2': (D(1),2), 'fee20': (D(2),1), 'tick3': (D(1),3)}
SINGLE = {'medium':('fee15','tick2'), 'high':('fee20','tick3')}


def check(ok, reason):
    if not ok:
        raise ValueError('LEVERS52_'+reason)


def protocol():
    w.protocol()
    raw = (w.f.ROOT/'docs/research/subing-adaptive-levers52.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN, 'PLAN')
    check(w.base.costs.PROFILES=={'base':(D(1),1),'medium':(D('1.5'),2),'high':(D(2),3)},'BASE_COSTS')


class Single(w.Replay):
    cost_profiles = PROFILES


def study(n):
    protocol()
    ex, physical = w.prepare(n)
    scales = training.verdicts(n)
    ids = {}
    for arm in w.ARMS:
        for key, (rate, ticks) in PROFILES.items():
            run = Single(n,ex,physical,key,arm,scales,training.POLICY)
            run.policy += ':single_cost52:' + PLAN
            book = run.book
            run.book = type(book)(w.payload_hash((book.run_id,run.policy)),book.policy,calendar=book.calendar)
            report = w.audited_report(run.drive(),arm)
            report.update(cost_protocol=PLAN, rate=rate, ticks=ticks, source_matrix=MATRIX)
            digest = w.base.entry.store(OUTPUT/'accounts',report).stem
            ids[n,arm,key] = digest
            print(n,arm,key,digest,flush=True)
    return ids


def split(b, fee, tick, joint):
    interaction = joint - fee - tick + b
    fee_effect, tick_effect = fee - b + interaction/2, tick - b + interaction/2
    check(fee_effect+tick_effect == joint-b, 'CONSERVATION')
    return dict(fee_only=fee-b,tick_only=tick-b,interaction=interaction,
                fee_effect=fee_effect,tick_effect=tick_effect,change=joint-b)


def path(report):
    return tuple((r['contract'],r['side'],r['fill_at'],r['action'],r['quantity']) for r in report['fills'])


def evaluate(ids):
    protocol()
    check(set(ids)=={(n,a,k) for n in w.FOLDS for a in w.ARMS for k in PROFILES}
          and len(set(ids.values()))==64, 'MATRIX')
    parent = w.f.matched.read(w.OUTPUT,MATRIX)['results']
    results, runs = {},set()
    for n in w.FOLDS:
        ex = w.execution.read_fold(w.TERMS[n])
        end = next(r for r in reversed(ex.minutes) if r.active_rank1)
        results[str(n)] = {}
        for a in w.ARMS:
            reports = {}
            paths, metrics, signals, factors, scale = {}, {}, set(), set(), set()
            for key in (*w.f.PROFILES,*PROFILES):
                if key in PROFILES:
                    digest = ids[n,a,key]
                    r = w.f.matched.read(OUTPUT/'accounts',digest)
                    check(r['cost_protocol']==PLAN and r['source_matrix']==MATRIX and
                          (D(r['rate']),r['ticks'])==PROFILES[key], 'PROFILE')
                else:
                    digest = parent[str(n)]['groups'][a][key]['account']
                    r = w.f.matched.read(w.OUTPUT/'accounts',digest)
                check((r['fold'],r['arm'],r['costs'],r['protocol'],r['terms'],r['fold_sha']) ==
                      (n,a,key,w.PLAN,w.TERMS[n],w.FOLDS[n]) and r['run_id'] not in runs and
                      r['minute_count']==len(ex.minutes) and r['signals']==w.payload_hash(r['signal_decisions'])
                      and [row['day'] for row in r['daily']]==list(map(str,sorted(ex.settlement)))
                      and all(D(d['settlement'])==ex.settlement[w.tapes.DAY(d['day'])] for d in r['daily']), 'PAIR')
                runs.add(r['run_id'])
                signals.add(r['signals'])
                factors.add(w.payload_hash(r['factors']))
                scale.add(r['scale'])
                paths[key] = path(r)
                metrics[key] = dict(account=digest,**w.inspect(r,end))
                reports[key] = r['order_events']
            check(len(signals)==len(factors)==len(scale)==1,'INPUT_DRIFT')
            shifts = {}
            for level in LEVELS:
                fee,tick = SINGLE[level]
                parts = split(*(metrics[k]['net'] for k in ('base',fee,tick,level)))
                shifts[level] = dict(**parts,fee_same=paths[fee]==paths['base'],
                    tick_same=paths[tick]==paths['base'], joint_same_as_tick=paths[level]==paths[tick],
                    rejected={k:sum(row['status']=='REJECTED' and row['reason']=='SLIPPAGE_OUTSIDE_BAR'
                                    for row in reports[k]) for k in ('base',fee,tick,level)})
            results[str(n)][a] = dict(metrics=metrics,shifts=shifts)
    return w.base.entry.store(OUTPUT,dict(source=MATRIX, protocol=PLAN, results=results))


def overview(digest):
    body = w.f.matched.read(OUTPUT,digest)
    check((body['source'],body['protocol'])==(MATRIX,PLAN),'SOURCE')
    for a in w.ARMS:
        group = [row[a] for row in body['results'].values()]
        for level in LEVELS:
            values = [r['shifts'][level] for r in group]
            print(a,level,{k:str(mean(D(x[k]) for x in values)) for k in
                ('fee_only','tick_only','interaction','fee_effect','tick_effect','change')},
                {k:sum(s[k] for s in values) for k in ('fee_same','tick_same','joint_same_as_tick')},
                {k:(sum(v['rejected'][k] for v in values), sum(r['metrics'][k]['closed']['closed'] for r in group))
                 for k in values[0]['rejected']})


if __name__ == '__main__':
    path_result = evaluate({k:v for n in w.FOLDS for k,v in study(n).items()})
    print(path_result)
    overview(path_result.stem)
