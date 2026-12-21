"""Prospective prior-minute execution flag on frozen JM opening-stress accounts."""
from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_original.account import _known_bounds, _quote
from scripts.research import subing_adaptive_legs66 as l

h,f,j,t,w,c = l.h,l.f,l.joint,l.t,l.w,l.c
AT,ZERO = l.AT,D(0)
PLAN = '4b3cfe7f496a3e3b82020ead14496d19da753aab60aa0c838bef4e3a100bfcf1'
SOURCE = '52ef887b6f368c544f8c212608eaf0c3d71a043874fd7ec510ac3e0b1fc42144'
OUTPUT = f.ROOT/'output/subing-adaptive-67/feasible'
WAIT = 'WAIT_PRIOR_COMPLETED_MINUTE_QUOTE_RISK'


def check(ok, detail):
    if not ok:
        raise ValueError('FEASIBLE67_' + detail)


def protocol():
    raw = (f.ROOT/'docs/research/subing-adaptive-feasible67.md').read_bytes()
    text,mark,_ = raw.partition('\n## 结果\n'.encode())
    check(mark and sha256(text).hexdigest()==PLAN,'PLAN')
    original = f.holding.read(l.OUTPUT,SOURCE)
    refs = l.protocol()
    check((original['protocol'],original['source'])==(l.PLAN,l.SOURCE),'SOURCE')
    cheap = original['accounts']['1/1']['account']
    cost = original['accounts']['2/1']['account']
    high = f.holding.read(l.OUTPUT/'accounts',cost)
    check(refs[1][0]==cheap and (high['entry_ticks'],high['exit_ticks'],D(high['fee_factor']),high['parent'])==
          (2,1,1,refs[2][0]) and high['signals']==refs[1][1]['signals'] and
          high['signal_decisions']==refs[1][1]['signal_decisions'],'CORNERS')
    return {1:refs[1],2:(cost,high)},original


def quote_scope(row, side):
    bar,terms = row.execution.bar,row.execution.facts
    first, a = _quote(row,side,True,1)
    second, b = _quote(row,side,True,2)
    size = 4*row.minimum_order if row.minimum_order is not None else None
    ready = size is not None and _known_bounds(row,size) is None and bar.volume>=size and row.active_rank1
    return dict(contract=bar.physical_contract,day=bar.trading_day,at=bar.bar_end,source=bar.source_identity,
                terms=terms.source_id,close=bar.close,low=bar.low,high=bar.high,volume=bar.volume,tick=terms.tick_size,
                quantity=size,ready=ready,one_tick=first,two_ticks=second,one_reason=a,two_reason=b,
                risk=ready and a is None and b=='SLIPPAGE_OUTSIDE_BAR')


def forecast(rows, market):
    evidence = {}
    for row in rows:
        if not row['action'].startswith('OPEN_'):
            continue
        at,known,contract,side = AT(row['at']),AT(row['confirmed_at']),row['contract'],row['side']
        minute = market.rows[contract,at]
        bar = minute.execution.bar
        check(at==bar.bar_end and minute.active_rank1 and bar.physical_contract==contract and
              at<known==at+l.base.p9.TICK and max(bar.confirmed_at,minute.facts_known_at,minute.received_at)<=known,
              'FORECAST_PREFIX')
        quote=quote_scope(minute,side)
        evidence[at] = dict(known=known,signal_source=row['source'],side=side,**quote)
    check(len(evidence)==331,'TECHNICAL_SCOPE')
    return evidence


def filter_rows(rows, signals):
    result = dict(rows)
    for at, p in signals.items():
        if not p['risk']:
            continue
        row = rows[at]
        stamp = row['confirmed_at']
        if isinstance(stamp,str):
            stamp = AT(stamp)
        check(row['at']==at and row['contract']==p['contract'] and row['action']=='OPEN_'+p['side'] and
              stamp==p['known'],'FILTER_SOURCE')
        result[at] = dict(row,action=WAIT,prior_action=row['action'],prior_reason=row['reason'],reason=WAIT,
                          evidence=w.payload_hash((PLAN,row['evidence'],p)))
    return result


def prepare():
    refs,old = protocol()
    prep = h.prepare(market_only=True)
    market = f.retry.Market(prep[0])
    origins,late,_,narrow = j.protocol()
    waits,_,_ = j.prove_filter(prep,j.geometry(origins[1][1]),narrow)
    predictions = forecast(refs[1][1]['signal_decisions'],market)
    seal = l.base.entry.store(OUTPUT,dict(protocol=PLAN,source=SOURCE,kind='pre_order_forecast',
                                        sealed=list(predictions.values()))).stem
    print('signal forecast',seal,'flagged',sum(p['risk'] for p in predictions.values()),flush=True)
    return refs,old,prep,late,waits,market,predictions,seal


def replay(prepared, late, ticks, parent, waits, forecast_rows):
    digest,reference = parent
    run = h.Replay(prepared,'rank59','base',late)
    ordinary = run.book
    frozen = j.filt.filtered(run.rows,waits)
    check(c.short._wire(list(frozen.values()))==reference['signal_decisions'] and run.scale_hash==reference['scale'],'CONTROL')
    run.rows = filter_rows(frozen,forecast_rows)
    run.signal_hash = w.payload_hash(list(run.rows.values()))
    run.profile = f'feasible67_open{ticks}_exit1'
    run.policy = reference['version']+':'+PLAN
    run.arm = reference['arm']
    identity = w.payload_hash((reference['run_id'],run.policy,run.signal_hash,ticks))
    run.book = l.Account(identity,l.Policy(**dict(asdict(ordinary.policy),slippage_ticks=ticks,exit_ticks=1)),
                         calendar=ordinary.calendar)
    body = l.record(run.drive(),prepared[0],(ticks,1),digest)
    body.update(protocol=PLAN,source=SOURCE)
    return l.base.entry.store(OUTPUT/'accounts',body).stem


def counts(rows):
    by_group = defaultdict(Counter)
    for row in rows:
        for k in ('all',row['span'],row['side']):
            group = by_group[k]
            group['signals'] += 1
            group['flagged'] += int(row['risk'])
            group['direct_old_reject'] += int(row['direct_old_reject'])
            group['old_reject_flagged'] += int(row['direct_old_reject'] and row['risk'])
            if row['outcome'] is None:
                group['no_eligible_market_minute'] += 1
            else:
                group['TP' if row['outcome']['risk'] and row['risk'] else
                      'FN' if row['outcome']['risk'] else 'FP' if row['risk'] else 'TN'] += 1
    return {key:dict(group) for key,group in sorted(by_group.items())}


def outcomes(predictions, source_rows, market, seam):
    actual = {tuple(r['anchor']):r for r in source_rows if r['reason']=='ACTUAL_SAME_MINUTE_QUOTE_BOUNDARY'}
    all_clocks = {at:market.candidate_after(p['contract'],p['known']) for at,p in predictions.items()}
    result = []
    for at,p in predictions.items():
        clock = all_clocks[at]
        minute = market.rows[p['contract'],clock] if clock is not None else None
        source = market.rows[p['contract'],at].execution.bar
        outcome = None
        if minute is not None:
            target = minute.execution.bar
            if (target.trading_day,target.session_open_at)==(source.trading_day,source.session_open_at):
                check(clock>max(p['known'],minute.facts_known_at),'AFTER_SIGNAL_ONLY')
                candidate = quote_scope(minute,p['side'])
                outcome = candidate if candidate['ready'] else None
        key = p['contract'],p['side'],at.isoformat()
        if key in actual:
            check(outcome and outcome['risk'] and AT(actual[key]['after']['at'])==clock,'REJECT_ANCHOR')
        result.append(dict(p,span='early' if at<seam else 'late',outcome=outcome,direct_old_reject=key in actual))
    check(sum(row['direct_old_reject'] for row in result)==len(actual)==53,'53_OUTCOMES')
    return result


def fixed_path(cheap, high, market, round_a, round_b):
    grouped = defaultdict(lambda:dict(count=0,gross=ZERO,fees=ZERO,floating=ZERO,net=ZERO))
    rows = []
    for key in sorted(round_a.keys() | round_b.keys(),key=lambda k:k[2]):
        a,b = round_a.get(key),round_b.get(key)
        if a and b:
            band = 'SAME_LEGS' if a.shape==b.shape else 'CHANGED_COMMON'
        else:
            band = 'ONE_ONLY' if a else 'TWO_ONLY'
        d = l.frag.difference(l.frag.economics(a),l.frag.economics(b))
        row = dict(anchor=key,group=band,delta=d)
        v = grouped[band]
        v['count']+=1
        v['gross']+=d['gross']
        v['fees']+=d['fee_effect']
        v['floating']+=d['settlement_mark']
        v['net']+=d['net']
        if band=='SAME_LEGS':
            qty,fixed_tick = a.legs[0]['quantity'],market.rows[key[0],AT(a.legs[0]['fill_at'])].execution.facts
            check(all(D(p['price'])==D(q['price']) for p,q in zip(a.legs[1:],b.legs[1:],strict=True)) and
                  d['gross']+d['settlement_mark']==-qty*fixed_tick.tick_size*fixed_tick.multiplier,'SAME_OPEN_ONE_TICK')
        rows.append(row)
    check(sum(x['net'] for x in grouped.values())==D(high['settled_net'])-D(cheap['settled_net']),'PATH_BRIDGE')
    return dict(groups=dict(grouped),rows=rows)


def analyze(context, ids):
    refs,old,prepared,late,waits,market,predictions,seal = context
    check(set(ids)=={1,2} and len(set(ids.values()))==2,'ACCOUNTS')
    check([x for x in f.holding.read(OUTPUT,seal)['sealed']]==c.short._wire(list(predictions.values())),'FORECAST_SEAL')
    proof = outcomes(predictions,old['edges']['1/1:2/1']['rows'],market,prepared[2])
    results = {}
    base_rounds = {}
    original_rows = {AT(r['at']):dict(r,at=AT(r['at'])) for r in refs[1][1]['signal_decisions']}
    filtered = filter_rows(original_rows,predictions)
    blocked = {(p['contract'],p['side'],at) for at,p in predictions.items() if p['risk']}
    for ticks,(parent,original) in refs.items():
        report = f.holding.read(OUTPUT/'accounts',ids[ticks])
        check((report['source'],report['protocol'],report['parent'],report['entry_ticks'],report['exit_ticks'],D(report['fee_factor']))==
              (SOURCE,PLAN,parent,ticks,1,1),'NEW_BOOK')
        j.verify_report(report,dict(original,costs=report['costs']),c.short._wire(list(filtered.values())),market)
        a,b = [l.audit_rounds(obj,market,(ticks,1)) for obj in (original,report)]
        base_rounds[ticks] = a
        p6 = l.check_plans(report,market,(ticks,1))
        risk = l.frag.recognize_risk(report,b)
        before,after = (t.metrics(r,market.execution,market) for r in (original,report))
        pair = j.filt.pair(a,b,blocked,original,report,market,ticks)
        for row in pair['changes']:
            if row['key'] in blocked:
                row['current'] = WAIT
        quarters = [dict(end=r['end'],shift=s['net']-r['net']) for r,s in zip(before['quarters'],after['quarters'],strict=True)]
        check(sum(r['shift'] for r in quarters)==pair['delta'],'QUARTERS')
        results[str(ticks)] = dict(account=ids[ticks],parent=parent,before=before,after=after,paths=pair,quarters=quarters,
                                   p6_plans=p6,p7_halts=len(risk['halts']))
        print('audited',ticks,report['settled_net'],pair['delta'],flush=True)
    baseline = fixed_path(refs[1][1],refs[2][1],market,base_rounds[1],base_rounds[2])
    return l.base.entry.store(OUTPUT,dict(protocol=PLAN,source=SOURCE,predictions=seal,calibration=counts(proof),
                                        labelled=proof,original_attribution=baseline,results=results))


def study(ids=None):
    context = prepare()
    r,_,p,late,waits,_,pred,_ = context
    if ids is None:
        ids = {ticks:replay(p,late,ticks,base,waits,pred) for ticks,base in r.items()}
    return analyze(context,ids)


if __name__=='__main__':
    print(study())
