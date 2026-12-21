"""One predeclared entry filter on the frozen continuous JM research replay."""
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_report56 as report
from scripts.research import subing_adaptive_cost52 as cost52

c = report.replay
w = c.w
read = c.short.holding53.read
PLAN = '44aaca31df7623bca8731ad1684690f60d6e230b964152a642a892088d0855c1'
VERSION = 'subing_candidate57_close_ema21_reference_friction_v1'
OUTPUT = w.OUTPUT.parent/'subing-adaptive-57/distance'


def check(ok,key):
    if not ok:
        raise ValueError('DISTANCE57_'+key)


def protocol():
    raw = (w.f.ROOT/'docs/research/subing-adaptive-distance57.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    frozen = read(c.OUTPUT,report.SUMMARY)
    check(frozen['protocol']==c.PLAN,'PARENT')
    return {(g['arm'],g['cost']):g for g in frozen['groups'] if g['mode']=='short'}


def estimate(side,price,ema,terms):
    check(side in ('LONG','SHORT') and min(price,ema,terms.multiplier,terms.tick_size)>0,'BASIS')
    room = (price-ema)*(1 if side=='LONG' else -1)*terms.multiplier
    entry,today,later = (terms.fees.amount(k,price,terms.multiplier) for k in ('open','close_today','close'))
    slippage = terms.tick_size*terms.multiplier*2
    hurdle = entry+max(today,later)+slippage
    return dict(price=price,ema=ema,room=room,entry=entry,today=today,later=later,slippage=slippage,
                hurdle=hurdle,allowed=room>hurdle)


def examine(row,bar15,minute):
    bar,terms = minute.execution.bar,minute.execution.facts
    check(minute.active_rank1 and minute.facts_known_at < row['confirmed_at'] and
          minute.received_at <= row['confirmed_at'] and row['at']==bar.bar_end==c.AT(bar15['bar_end']) and
          row['confirmed_at']==c.AT(bar15['confirmed_at'])==row['at']+c.base.p9.TICK and
          row['contract']==terms.physical_contract==bar.physical_contract and
          str(bar.trading_day)==bar15['trading_day']==str(terms.trading_day) and
          row['source']==bar15['source'] and bar15['completed'] and bar15['quality']=='VERIFIED' and
          row['action']=='OPEN_'+row['side'] and bar.close==D(bar15['close']), 'CLOCK_OR_SOURCE')
    return dict(at=row['at'],contract=row['contract'],side=row['side'],terms=terms.source_id,
                fees=terms.fees.source_id,known=minute.facts_known_at,source=row['evidence'],
                **estimate(row['side'],bar.close,D(bar15['ema']),terms))


def replay(prepared,arm,cost,parent):
    original = read(c.OUTPUT/'accounts',parent['account'])
    run = c.Replay(prepared,arm,'short',cost)
    check(original['signals']==run.signal_hash and original['run_id']==run.book.run_id,'PARENT_ID')
    # Use the unscaled reference schedule for the gate in all three cost scenarios.
    minutes = {m.execution.bar.bar_end:m for m in prepared[0].minutes if m.active_rank1}
    gates = []
    for at,row in run.rows.items():
        if row['action'].startswith('OPEN_'):
            _,candle = run.segments[row['contract']][0].pair('15m',at)
            gate = examine(row,candle,minutes[at])
            gates.append(gate)
            if not gate['allowed']:
                run.rows[at] = dict(row,action='WAIT_DISTANCE57',reason=VERSION,
                                    evidence=w.payload_hash((PLAN,gate)))
    run.signal_hash = w.payload_hash(list(run.rows.values()))
    run.policy += ':'+VERSION+':'+PLAN
    b = run.book
    run.book = type(b)(w.payload_hash((b.run_id,PLAN,run.signal_hash)),b.policy,calendar=b.calendar)
    r = c.audited_report(run.drive())
    r.update(protocol=PLAN,parent=parent['account'],gates=gates)
    digest = c.base.entry.store(OUTPUT/'accounts',r).stem
    print(arm,cost,digest,r['settled_net'],flush=True)
    return digest


def study(arm):
    parents = protocol()
    inputs = c.prepare()
    return {(arm,cost):replay(inputs,arm,cost,parents[arm,cost]) for cost in w.f.PROFILES}


def reconcile(old,new):
    blocked = {(x['contract'],x['side'],x['at']) for x in new['gates'] if not x['allowed']}
    expected = [x['at'] for x in new['gates'] if x['allowed']]
    check(expected==[x['at'] for x in new['attempts']] and
          [x['at'] for x in new['gates']]==[x['at'] for x in old['attempts']], 'ATTEMPTS')
    changes = c.compare_paths([old],new)
    check(not blocked.intersection(c.rounds(new)), 'BLOCKED_OPEN')
    for row in changes:
        key = row['contract'],row['side'],row['signal']
        row['direct'] = key in blocked
        check(not row['direct'] or row['kind']=='REMOVED','SCREEN_RESULT')
        def net(legs):
            return sum((D(t[7])-D(t[5]) for t in legs or []),D(0))
        row['realized_difference'] = net(row['after'])-net(row['before'])
    realized = sum((x['realized_difference'] for x in changes),D(0))
    check(realized==D(new['daily'][-1]['cash'])-D(old['daily'][-1]['cash']), 'REALIZED')
    direct = sum((x['realized_difference'] for x in changes if x['direct']),D(0))
    net = D(new['settled_net'])-D(old['settled_net'])
    return dict(blocked=len(blocked),direct=direct,other=realized-direct,unrealized=net-realized,
                delta=net,changes=changes)


def switches(r):
    return [(x['at'],x['previous'],x['current']) for x in r['switches']]


def evaluate(ids):
    parents = protocol()
    check(set(ids)==set(parents) and len(set(ids.values()))==9,'MATRIX')
    ex,physical,_,_ = c.prepare()
    factors = {k:t.identity for k,t in physical.items()}
    minutes = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in ex.minutes}
    end = next(m for m in reversed(ex.minutes) if m.active_rank1)
    anchors,results,runs = {},[],set()
    for arm in c.ARMS:
        for cost in w.f.PROFILES:
            parent = parents[arm,cost]
            old = read(c.OUTPUT/'accounts',parent['account'])
            digest = ids[arm,cost]
            r = read(OUTPUT/'accounts',digest)
            check((r['parent'],r['protocol'],r['arm'],r['costs'],r['version'])==
                  (parent['account'],PLAN,arm,cost,old['version']+':'+VERSION+':'+PLAN) and
                  r['run_id']==w.payload_hash((old['run_id'],PLAN,r['signals'])) and r['run_id'] not in runs,
                  'IDENTITY')
            runs.add(r['run_id'])
            check(all(old[k]==r[k] for k in ('mode','window','scale','factors','terms','minute_count'))
                  and r['factors']==factors and switches(old)==switches(r)
                  and r['signals']==w.payload_hash(r['signal_decisions']) and
                  anchors.setdefault(arm,(r['signals'],r['gates']))==(r['signals'],r['gates']), 'PAIRED')
            gates = iter(r['gates'])
            for row,after in zip(old['signal_decisions'],r['signal_decisions'],strict=True):
                expected = row
                if row['action'].startswith('OPEN_'):
                    gate = next(gates)
                    bar = minutes[row['contract'],c.AT(row['at'])]
                    check((gate['at'],gate['source'],gate['contract'],gate['side'])==
                          (row['at'],row['evidence'],row['contract'],row['side']) and
                          bar.facts_known_at==c.AT(gate['known']) < c.AT(row['confirmed_at']) and
                          gate['terms']==bar.execution.facts.source_id and gate['fees']==bar.execution.facts.fees.source_id,
                          'SOURCE')
                    _, candle = physical[row['contract']].pair('15m',c.AT(row['at']))
                    check(candle.ema==D(gate['ema']) and candle.source==row['source'] and
                          candle.close==bar.execution.bar.close and candle.known_at==c.AT(row['confirmed_at']),
                          'EMA_SOURCE')
                    facts = estimate(row['side'],bar.execution.bar.close,candle.ema,bar.execution.facts)
                    check(c.short._wire(facts)=={k:gate[k] for k in facts}, 'HURDLE')
                    if not gate['allowed']:
                        expected = dict(row,action='WAIT_DISTANCE57',reason=VERSION,evidence=w.payload_hash((PLAN,gate)))
                check(expected==after, 'GATE_CHANGE')
            check(next(gates,None) is None,'EXTRA')
            summary = w.inspect(r,end)
            cost52.trace(r,minutes,end,ex.settlement[end.execution.bar.trading_day])
            worst = c.equity_path(r,ex)
            nets = sorted(D(x['net']) for x in r['closed'])
            results.append(dict(arm=arm,cost=cost,parent=parent['account'],account=digest,relative_dd=worst,
                                without_best=sum(nets[:-1],D(0)) if nets else None,
                                **reconcile(old,r),**summary))
    return c.base.entry.store(OUTPUT,dict(version=VERSION,protocol=PLAN,source=report.SUMMARY,
                                         results=results,independent_score=None))


if __name__=='__main__':
    all_ids = {}
    for name in c.ARMS:
        all_ids.update(study(name))
    print(evaluate(all_ids))
