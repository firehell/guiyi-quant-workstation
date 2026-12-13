"""Assess the prior confirmed 30m range on continuous JM15 books. Research only."""
from collections import Counter
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_box60 as box
from scripts.research import subing_adaptive_friction60 as grid
from scripts.research import subing_adaptive_history60 as h
from scripts.research.subing_adaptive_report60 import STRESS

PLAN = 'd8cfc7ac61ad582db8557abb58f8063c4448a9a15083c630fe3be6a2f8f131d5'
VERSION = 'subing_candidate61_rank59_confirmed_range_wait_v1'
OUTPUT = grid.ROOT/'output/subing-adaptive-61/filter'
CASES = {'base':(D(1),1), 'fee1_tick2':(D(1),2), 'medium':(D('1.5'),2), 'high':(D(2),3)}
WAIT = 'WAIT_R5_V2_BOX'
AT = h.c.AT
MAIN = '7c97271301d93ce133719bce09061b334017a643d34fb715975117da6a547c9b'
NARROW = '08db18ecb7552f2ef4ed8b80a7148d023db57d2b8be6376c4bee4cf38832e44c'
ONE = timedelta(minutes=1)
WIDTH = 15 * ONE


def check(condition, why):
    if not condition:
        raise ValueError('FILTER61_' + why)


def controls():
    text = (h.w.f.ROOT/'docs/research/subing-adaptive-filter61.md').read_bytes()
    check(sha256(text.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN, 'PLAN')
    ordinary = h.d.read(h.OUTPUT,h.SUMMARY)
    extra = h.d.read(h.OUTPUT,STRESS)
    check(ordinary['protocol']==h.PLAN and extra['source']==h.SUMMARY and
          extra['protocol']==h.ADDITION and extra['grid']==h.GRID, 'SOURCE')
    refs = {g['cost']:g for g in ordinary['groups'] if g['arm']=='rank59'}
    refs['fee1_tick2'] = extra
    check(refs.keys()==CASES.keys(), 'COSTS')
    return refs


def filtered(rows, waits):
    check(waits.keys() <= rows.keys(), 'CLOCK')
    result = dict(rows)
    for at, digest in waits.items():
        row = rows[at]
        check(at==row['at'] and at.tzinfo is not None and row['frequency']=='15m' and
              len(digest)==64 and set(digest)<=set('0123456789abcdef'), 'EVIDENCE')
        action = box.diagnostic(row['action'],box.WAIT)
        if action != row['action']:
            check(action==WAIT and row['action']=='OPEN_'+row['side'], 'ACTION')
            result[at] = dict(row,action=action,box_proof=digest,prior_action=row['action'],
                              prior_reason=row['reason'],reason=box.WAIT,
                              evidence=h.w.payload_hash((VERSION,row['evidence'],digest)))
    return result


def volume_gate(current, prior, durations):
    if prior is None or any(durations.get(AT(x['bar_end']))!=WIDTH for x in (prior,current)):
        return 'UNPROVEN'
    check(AT(prior['confirmed_at'])<AT(current['bar_end']), 'VOLUME_CLOCK')
    a,b = D(prior['volume']), D(current['volume'])
    check(a.is_finite() and b.is_finite() and min(a,b)>=0, 'VOLUME')
    return 'DECREASE' if b<a else 'NO_DECREASE'


def subset(prepared, waits):
    raw = (h.w.f.ROOT/'docs/research/subing-adaptive-filter61.md').read_bytes()
    check(sha256(raw.split('\n### 追加结果\n'.encode(),1)[0]).hexdigest()==NARROW, 'ADDENDUM')
    ex,physical,_ = prepared
    spans, observed, evidence, selected = {}, {}, [], {}
    for item in ex.calendar:
        for session in item.sessions:
            if ex.rank1_by_day[session.trading_day]!=item.contract:
                continue
            start = session.start
            while start<session.end:
                end = min(start+WIDTH,session.end)
                check(end not in spans, 'DUPLICATE_BUCKET')
                spans[end] = end-start
                start = end
    for minute in ex.minutes:
        if minute.active_rank1:
            b = minute.execution.bar
            observed[b.physical_contract,b.bar_end] = D(b.volume)
    for name,tape in physical.items():
        bars = tape.data['15m']
        for i, row in enumerate(bars):
            at = AT(row['bar_end'])
            if row['phase']!='OWNED' or at not in waits:
                continue
            prev = bars[i-1] if i and bars[i-1]['phase']=='OWNED' else None
            verdict = volume_gate(row,prev,spans)
            if verdict!='UNPROVEN':
                for candle in (prev,row):
                    t = AT(candle['bar_end'])
                    check(sum(observed[name,t-j*ONE] for j in range(15))==D(candle['volume']), 'MINUTE_VOLUME')
            proof = dict(contract=name,at=at,source=row['source'],volume=row['volume'],box=waits[at],
                         previous_source=prev and prev['source'], previous_volume=prev and prev['volume'],
                         verdict=verdict)
            evidence.append(proof)
            if verdict=='DECREASE':
                selected[at] = h.w.payload_hash((NARROW,proof))
    check(len(evidence)==len(waits) and {x['at'] for x in evidence}==waits.keys(), 'BOX_COVERAGE')
    return selected,evidence


def start(prepared, waits, cost, parent, ref, narrow):
    from scripts.research import subing_adaptive_box61 as physical
    profile = 'base' if cost=='fee1_tick2' else cost
    run = h.Replay(prepared,'rank59',profile,parent)
    factor,ticks = CASES[cost]
    book = run.book
    check(h.base.costs.PROFILES[profile][0]==factor and ref['costs']==cost and
          ref['terms']==run.source and ref['signals']==run.signal_hash and ref['scale']==run.scale_hash and
          ref['signal_decisions']==h.c.short._wire(list(run.rows.values())) and not book.tape, 'CONTROL')
    run.rows = filtered(run.rows,waits)
    changed = [at for at,r in run.rows.items() if r['action']==WAIT]
    check(len(run.rows)==1379 and (narrow or sum(at>=prepared[2] for at in changed)==9), 'COVERAGE')
    run.signal_hash = h.w.payload_hash(list(run.rows.values()))
    run.profile = cost
    run.arm = 'rank59_box61'
    run.policy = ':'.join((VERSION,PLAN,physical.PLAN,run.policy))
    if narrow:
        run.arm = 'rank59_box61_volume'
        run.policy += ':' + NARROW
    identity = h.w.payload_hash((book.run_id,run.policy,run.signal_hash,cost,factor,ticks))
    run.book = type(book)(identity,replace(book.policy,slippage_ticks=ticks),calendar=book.calendar)
    return run


def replay(prepared, waits, cost, ref, narrow):
    profile = 'base' if cost=='fee1_tick2' else cost
    folder, pin = h.protocol()['rank59',profile]
    parent = h.d.read(folder/'accounts',pin)
    control = h.d.read(h.OUTPUT/'accounts',ref['account'])
    run = start(prepared,waits,cost,parent,control,narrow)
    body = h.c.audited_report(run.drive())
    factor,ticks = CASES[cost]
    body.update(protocol=NARROW if narrow else PLAN,parent=ref['account'],fee_factor=factor,slippage_ticks=ticks)
    digest = h.base.entry.store(OUTPUT/'accounts',body).stem
    print(cost,digest,body['settled_net'],flush=True)
    return digest


def pair(before, after, removed, initial, final, market, ticks):
    old, new = grid.snapshot(initial),grid.snapshot(final)
    check(not (new[0].keys() & removed) and new[0].keys() | removed == old[0].keys(), 'ATTEMPTS')
    changes = []
    for k in sorted(before.keys() | after.keys() | removed, key=lambda k:k[2]):
        b, a = before.get(k), after.get(k)
        if k in removed:
            check(not a, 'WAIT_FILLED')
            kind = 'SKIPPED_TRADE' if b else 'NO_ORIGINAL_FILL'
        elif not b:
            kind = 'NEW_TRADE'
        elif not a:
            kind = 'LATER_LOST'
        elif b.shape==a.shape:
            check(b.realized==a.realized and b.floating==a.floating, 'SAME_PATH')
            continue
        else:
            kind = 'CHANGED'
        prior_reason = 'FILLED' if b else grid.no_attempt_reason(k,old,market,ticks,ticks)[0]
        next_reason = WAIT if k in removed else 'FILLED' if a else grid.no_attempt_reason(k,new,market,ticks,ticks)[0]
        delta = (a.settled if a else D(0))-(b.settled if b else D(0))
        cash = (a.realized if a else D(0))-(b.realized if b else D(0))
        changes.append(dict(key=k,kind=kind,prior=prior_reason,current=next_reason,net=delta,cash=cash,
                            floating=delta-cash,before=b.shape if b else None,after=a.shape if a else None))
    delta = D(final['settled_net'])-D(initial['settled_net'])
    realized = D(final['daily'][-1]['cash'])-D(initial['daily'][-1]['cash'])
    check(sum(x['net'] for x in changes)==delta and sum(x['cash'] for x in changes)==realized, 'BRIDGE')
    direct = sum((x['net'] for x in changes if x['kind']=='SKIPPED_TRADE'),D(0))
    return dict(changes=changes,kinds=Counter(x['kind'] for x in changes),direct=direct,
                indirect=delta-direct,delta=delta,cash_change=realized,p7=grid.gate_changes(old,new))


def study(selected=None, *, narrow=False):
    from scripts.research import subing_adaptive_box61 as physical
    refs = controls()
    prepared = h.prepare()
    waits = physical.waits(prepared)
    if narrow:
        waits,_ = subset(prepared,waits)
    print('witnesses',len(waits),flush=True)
    return {cost:replay(prepared,waits,cost,refs[cost],narrow) for cost in selected or CASES}


def evaluate(ids, *, narrow=False):
    from scripts.research import subing_adaptive_box61 as physical
    refs = controls()
    check(ids.keys()==CASES.keys() and len(set(ids.values()))==len(CASES), 'MATRIX')
    prepared = h.prepare()
    waits = physical.waits(prepared)
    protocol = NARROW if narrow else PLAN
    supplement = {}
    if narrow:
        waits,evidence = subset(prepared,waits)
        supplement = dict(main=MAIN,volume=evidence)
    ex,_,seam = prepared
    market = grid.retry.Market(ex)
    results = []
    common = {}
    ends = [x['end'] for x in refs['base']['quarters']]
    for cost,(factor,ticks) in CASES.items():
        ref = refs[cost]
        initial = h.d.read(h.OUTPUT/'accounts',ref['account'])
        final = h.d.read(OUTPUT/'accounts',ids[cost])
        rows = final['signal_decisions']
        source = {AT(x['at']):dict(x,at=AT(x['at'])) for x in initial['signal_decisions']}
        expected = h.c.short._wire(list(filtered(source,waits).values()))
        check(rows==expected and len(rows)==1379 and final['signals']==h.w.payload_hash(rows)
              and common.setdefault('signals',final['signals'])==final['signals']
              and all(final[k]==initial[k] for k in ('scale','terms','factors','mode','window','minute_count','costs'))
              and (final['protocol'],final['parent'],final['arm'],D(final['fee_factor']),final['slippage_ticks'])==
              (protocol,ref['account'],'rank59_box61_volume' if narrow else 'rank59_box61',factor,ticks)
              and [x['at'] for x in rows if x['action'].startswith('OPEN_')]==[x['at'] for x in final['attempts']],
              'SIGNAL_PARITY')
        removed = {grid.attempt_key(x) for x in rows if x['action']==WAIT}
        check((narrow or sum(k[2]>=seam for k in removed)==9) and len(removed)+len(final['attempts'])==341, 'COVERAGE')
        b = grid.audit_rounds(initial,market,factor,ticks)
        a = grid.audit_rounds(final,market,factor,ticks)
        diffs = pair(b,a,removed,initial,final,market,ticks)
        quarters = h.c.quarterly(final,ends)
        prior = h.c.quarterly(initial,ends)
        shifts = [x['net']-y['net'] for x,y in zip(quarters,prior,strict=True)]
        check(sum(shifts)==diffs['delta'], 'QUARTERS')
        best = max((x['net'] for x in diffs['changes']),default=D(0))
        results.append(dict(cost=cost,account=ids[cost],parent=ref['account'],relative_dd=h.c.equity_path(final,ex),
                            quarters=quarters,shifts=shifts,early=sum(shifts[:5]),late=sum(shifts[5:]),
                            without_best_shift=diffs['delta']-max(D(0),best),
                            without_best_quarter=diffs['delta']-max(D(0),max(shifts)),
                            **h.w.inspect(final,market.end), **diffs))
    return h.base.entry.store(OUTPUT,dict(protocol=protocol,**supplement,version=VERSION,box=physical.PLAN,source=h.SUMMARY,
                              stress=STRESS,waiting_points=len(waits),waited=len(removed),
                              actions=Counter(x['action'] for x in rows),results=results,independent_score=None))


if __name__=='__main__':
    main = evaluate(study())
    check(main.stem==MAIN,'MAIN_REPLAY')
    print(main)
    print(evaluate(study(narrow=True),narrow=True))
