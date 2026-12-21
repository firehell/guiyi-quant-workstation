"""Single-factor continuous JM experiment against the sealed Q75 / short baseline."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_distance57 as d
from scripts.research import subing_adaptive_rank59 as rank

c,w = d.c,d.w
PLAN = '3aa5327cb98fd083e2f044607e185a4bf737831f269de641f82970f88b219fb4'
VERSION = 'subing_candidate59_prefix_median_short_v1'
OUTPUT = rank.OUTPUT.parent/'account'


def check(ok,key):
    if not ok:
        raise ValueError('ACCOUNT59_'+key)


def protocol():
    for key,digest in [('account',PLAN),('rank',rank.PLAN)]:
        raw = (w.f.ROOT/f'docs/research/subing-adaptive-{key}59.md').read_bytes()
        check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==digest,'PLAN')
    frozen = d.read(c.OUTPUT,d.report.SUMMARY)
    check(frozen['protocol']==c.PLAN,'PARENT')
    return {g['cost']:g for g in frozen['groups'] if (g['arm'],g['mode'])==('Q','short')}


def adapt(run,old):
    check(run.book.run_id==old['run_id'] and run.signal_hash==old['signals'], 'REFERENCE')
    models = {k:rank.RankTape(tape.rows['15m'],contract=k,frequency='15m')
              for k,(tape,_) in run.segments.items()}
    scales = {}
    for at,ref in run.rows.items():
        cross = run.crosses[at]
        name = ref['contract']
        raw = run.segments[name][0].judge(cross)
        scale,previous = models[name].compare(cross)
        check(w.f.apply_rules(raw,cross,scale=previous)==ref,'CONTROL')
        run.rows[at] = w.f.apply_rules(raw,cross,scale=scale)
        scales[name,'15m',at] = scale
    run.arm = 'rank59'
    run.signal_hash = w.payload_hash(list(run.rows.values()))
    run.scale_hash = w.payload_hash([scales[k] for k in sorted(scales)])
    run.policy = ':'.join((VERSION,PLAN,rank.PLAN,c.short.PLAN))
    b = run.book
    identity = w.payload_hash((old['run_id'],run.policy,run.signal_hash,run.scale_hash))
    run.book = type(b)(identity,b.policy,calendar=b.calendar)


def attribute(old,new):
    cash = defaultdict(D)
    changes = c.compare_paths([old],new)
    for x in changes:
        def realized(legs):
            return sum((D(t[7])-D(t[5]) for t in legs or ()),D(0))
        x['cash_change'] = realized(x['after'])-realized(x['before'])
        cash[x['contract']] += x['cash_change']
    delta = D(new['settled_net'])-D(old['settled_net'])
    realized = D(new['daily'][-1]['cash'])-D(old['daily'][-1]['cash'])
    check(sum(cash.values())==realized,'CASH')
    return dict(changes=changes,by_contract=cash,delta=delta,unrealized_change=delta-realized,
                kinds=Counter(x['kind'] for x in changes))


def study():
    parents = protocol()
    prepared = c.prepare()
    ex = prepared[0]
    minutes = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in ex.minutes}
    end = next(m for m in reversed(ex.minutes) if m.active_rank1)
    results,anchors = [],{}
    for cost in w.f.PROFILES:
        parent = parents[cost]
        old = d.read(c.OUTPUT/'accounts',parent['account'])
        run = c.Replay(prepared,'Q','short',cost)
        adapt(run,old)
        body = c.audited_report(run.drive())
        body.update(protocol=PLAN,parent=parent['account'],model=rank.PLAN)
        account = c.base.entry.store(OUTPUT/'accounts',body).stem
        new = d.read(OUTPUT/'accounts',account)
        rows = new['signal_decisions']
        check(all(old[k]==new[k] for k in ('terms','mode','costs','factors','window','minute_count')) and
              d.switches(old)==d.switches(new) and new['version']==run.policy and new['arm']=='rank59'
              and new['run_id']==w.payload_hash((old['run_id'],run.policy,new['signals'],new['scale']))
              and len(rows)==806 and new['signals']==w.payload_hash(rows)
              and anchors.setdefault('input',(new['signals'],new['scale']))==(new['signals'],new['scale'])
              and [x['at'] for x in rows if x['action'].startswith('OPEN_')]==
              [x['at'] for x in new['attempts']], 'VARIANT')
        stats = w.inspect(new,end)
        d.cost52.trace(new,minutes,end,ex.settlement[end.execution.bar.trading_day])
        values = sorted(D(x['net']) for x in new['closed'])
        results.append(dict(cost=cost,account=account,parent=parent['account'],best=max(values,default=None),
                            without_best=sum(values[:-1],D(0)) if values else None,
                            quarters=c.quarterly(new,[x['end'] for x in parent['quarters']]),
                            relative_dd=c.equity_path(new,ex),**attribute(old,new),**stats))
        print(cost,account,new['settled_net'],flush=True)
    return c.base.entry.store(OUTPUT,dict(version=VERSION,protocol=PLAN,parent=d.report.SUMMARY,
                model=rank.PLAN,actions=Counter(x['action'] for x in rows),results=results,independent_score=None))


if __name__=='__main__':
    print(study())
