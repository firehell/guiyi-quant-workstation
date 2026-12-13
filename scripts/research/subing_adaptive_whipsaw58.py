"""Isolate a repeated EMA crossing proxy from the continuous JM short-management baseline."""
from bisect import bisect_left
from collections import defaultdict
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_distance57 as d

c, w = d.c, d.w
PLAN = '55160b6ba41a024f1dbaf077ce1f5af7d94aa5bfab997cd1014ea1296a1f5c7b'
VERSION = 'subing_candidate58_two_side_changes_6_v1'
OUTPUT = c.OUTPUT.parent.parent/'subing-adaptive-58/whipsaw'


def check(ok, key):
    if not ok:
        raise ValueError('WHIPSAW58_'+key)


def protocol():
    raw = (w.f.ROOT/'docs/research/subing-adaptive-whipsaw58.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    return d.protocol()


def transitions(distances):
    check(len(distances)==6 and all(v.is_finite() for v in distances), 'WINDOW')
    signs = [v>0 for v in distances if v]
    return sum(x!=y for x,y in zip(signs,signs[1:]))


def observe(tape, freq, at):
    ends = tape.ends[freq]
    idx = bisect_left(ends,at)
    check(idx>=5 and idx<len(ends) and ends[idx]==at, 'MISSING')
    bars = tape.data[freq][idx-5:idx+1]
    check(bars[-1]['phase']=='OWNED' and all(
        b['completed'] and b['quality']=='VERIFIED' and b['factor_ready'] and b['epoch']==bars[-1]['epoch']
        and c.AT(b['bar_end'])==t and c.AT(b['confirmed_at'])==t+c.base.p9.TICK
        for b,t in zip(bars,ends[idx-5:idx+1],strict=True))
        and all(c.AT(a['confirmed_at'])<c.AT(b['bar_end']) for a,b in zip(bars,bars[1:])), 'BAR')
    series = [D(b['close'])-D(b['ema']) for b in bars]
    count = transitions(series)
    return dict(distances=series, sources=[b['source'] for b in bars], changes=count, allowed=count<2)


def screen(row, tape):
    at = row['at'] if not isinstance(row['at'],str) else c.AT(row['at'])
    facts = observe(tape,'15m',at)
    check(row['contract']==tape.contract and row['source']==facts['sources'][-1] and
          row['action']=='OPEN_'+row['side'] and str(row['confirmed_at']).replace(' ','T')==
          (at+c.base.p9.TICK).isoformat(), 'SOURCE')
    gate = dict(at=row['at'],contract=row['contract'],side=row['side'],source=row['evidence'],**facts)
    after = row if gate['allowed'] else dict(row,action='WAIT_WHIPSAW58',reason=VERSION,
                                             evidence=w.payload_hash((PLAN,gate)))
    return after,gate


def apply(rows, physical):
    revised,gates = [],[]
    for row in rows:
        if row['action'].startswith('OPEN_'):
            row, gate = screen(row,physical[row['contract']])
            gates.append(gate)
        revised.append(row)
    return revised,gates


def study(arm):
    parents = protocol()
    prepared = c.prepare()
    ids = {}
    for cost in w.f.PROFILES:
        parent = parents[arm,cost]['account']
        original = d.read(c.OUTPUT/'accounts',parent)
        run = c.Replay(prepared,arm,'short',cost)
        check(original['signals']==run.signal_hash and original['run_id']==run.book.run_id,'PARENT')
        rows,gates = apply(run.rows.values(),prepared[1])
        run.rows = {r['at']:r for r in rows}
        run.signal_hash = w.payload_hash(rows)
        run.policy += ':'+VERSION+':'+PLAN
        b = run.book
        run.book = type(b)(w.payload_hash((b.run_id,PLAN,run.signal_hash)),b.policy,calendar=b.calendar)
        r = c.audited_report(run.drive())
        r.update(protocol=PLAN,parent=parent,gates=gates)
        digest = c.base.entry.store(OUTPUT/'accounts',r).stem
        print(arm,cost,digest,r['settled_net'],flush=True)
        ids[arm,cost] = digest
    return ids


def historical(physical, old, new):
    before = {x['at']:x for x in old}
    after = {x['at']:x for x in new}
    examples = []
    for case in c.audit.cases()['rows']:
        _,contract,freq,day,at,side = case['key']
        a,b = before[at],after[at]
        check((a['contract'],a['side'],freq)==(contract,side,'15m'), 'LABEL')
        hit = observe(physical[contract],freq,c.AT(at))
        def action(x):
            return 'WAIT' if x=='WAIT_WHIPSAW58' else c.audit.actions.action_class(x)
        left,right = action(a['action']),action(b['action'])
        check(left and right, 'ACTION')
        examples.append(dict(key=case['key'],cases=case['cases'],human=case['human'],before=left,after=right,
                             changes=hit['changes']))
    return dict(rows=examples,**{k:sum(x[k]==x['human'] for x in examples) for k in ('before','after')})


def realized_by_month(r):
    result = defaultdict(D)
    for x in r['changes']:
        result[x['contract']] += x['realized_difference']
    check(sum(result.values())==r['delta']-r['unrealized'], 'CASH')
    return dict(result)


def evaluate(ids):
    parents = protocol()
    check(set(ids)==set(parents) and len(set(ids.values()))==9,'MATRIX')
    ex,physical,_,_ = c.prepare()
    c01 = observe(physical['JM2501'],'30m',c.AT('2024-11-20T11:30:00+08:00'))
    minutes = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in ex.minutes}
    end = next(m for m in reversed(ex.minutes) if m.active_rank1)
    factors = {k:t.identity for k,t in physical.items()}
    anchors,results,labels = {},[],{}
    for (arm,cost),parent in parents.items():
        old = d.read(c.OUTPUT/'accounts',parent['account'])
        digest = ids[arm,cost]
        r = d.read(OUTPUT/'accounts',digest)
        check((r['parent'],r['protocol'],r['arm'],r['costs'],r['version'])==
              (parent['account'],PLAN,arm,cost,old['version']+':'+VERSION+':'+PLAN) and
              r['run_id']==w.payload_hash((old['run_id'],PLAN,r['signals'])), 'IDENTITY')
        check(all(old[k]==r[k] for k in ('mode','window','scale','factors','terms','minute_count'))
              and r['factors']==factors and d.switches(old)==d.switches(r)
              and r['signals']==w.payload_hash(r['signal_decisions']) and
              anchors.setdefault(arm,r['signals'])==r['signals'], 'PAIRED')
        expected,gates = apply(old['signal_decisions'],physical)
        check(expected==r['signal_decisions'] and c.short._wire(gates)==r['gates'], 'DECISIONS')
        if cost=='base':
            labels[arm] = historical(physical,old['signal_decisions'],expected)
        summary = w.inspect(r,end)
        d.cost52.trace(r,minutes,end,ex.settlement[end.execution.bar.trading_day])
        pair = d.reconcile(old,r)
        nets = sorted(D(x['net']) for x in r['closed'])
        results.append(dict(arm=arm,cost=cost,parent=parent['account'],account=digest,relative_dd=c.equity_path(r,ex),
                            without_best=sum(nets[:-1],D(0)) if nets else None,
                            cash_delta_by_contract=realized_by_month(pair),**pair,**summary))
    return c.base.entry.store(OUTPUT,dict(version=VERSION,protocol=PLAN,source=d.report.SUMMARY,
                                         results=results,c01=c01,labels=labels,independent_score=None))


if __name__=='__main__':
    print(evaluate({k:v for a in c.ARMS for k,v in study(a).items()}))
