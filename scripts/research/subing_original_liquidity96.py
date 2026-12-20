"""Test two pre-signal minute features against sealed JM first-quote receipts."""
from bisect import bisect_left
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256
import json
from statistics import median
import sys

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_switch95 as source

AT, MINUTE = source.AT, source.quotes.MINUTE
quotes, cohort, friction = source.quotes, source.cohort, source.friction
PLAN = '5e32fd0d8e9cf50f90645786a2688aff1d984e3ac36a853789f967c2a7995a11'
FLAGS = ('volume_lower', 'space_narrow', 'both')
LABELS = (quotes.DIRECT, 'BOTH_OPEN', 'BOTH_OUTSIDE')


def check(ok, reason):
    if not ok:
        raise ValueError('LIQUIDITY96_' + reason)


def session_index(calendar):
    by_contract = defaultdict(list)
    for instrument in calendar:
        by_contract[instrument.contract].extend(instrument.sessions)
    return {c: (tuple(s.end for s in seq), tuple(seq))
            for c, sessions in by_contract.items() for seq in [sorted(sessions, key=lambda s:s.end)]}


def signal_session(index, contract, at):
    ends, sessions = index[contract]
    i = bisect_left(ends, at)
    check(i < len(ends) and sessions[i].start < at <= ends[i] and sessions[i].known_at < at,
          'SIGNAL_SESSION')
    return sessions[i]


def history(key, known, session, rows):
    """Read exactly the ten strictly earlier keys. A missing predecessor stays missing."""
    contract, side, at = key
    check(side in ('LONG','SHORT') and session.start < at <= session.end and
          at < known and known-at < MINUTE, 'SIGNAL_FRONTIER')
    amounts = []
    for i in range(10, 0, -1):
        end = at-i*MINUTE
        if end <= session.start:
            return dict(missing='SHORT_SESSION_PREFIX', minutes=[])
        minute = rows.get((contract,end))
        if minute is None:
            return dict(missing='MISSING_PHYSICAL_MINUTE', minutes=amounts)
        bar,facts = minute.execution.bar,minute.execution.facts
        available = max(bar.confirmed_at, minute.received_at, minute.facts_known_at)
        if not (end == bar.bar_end <= bar.confirmed_at <= minute.received_at and available < at and
                bar.observation_eligible and minute.active_rank1 and bar.physical_contract == facts.physical_contract == contract
                and bar.trading_day == facts.trading_day == session.trading_day
                and bar.session_open_at == session.start and facts.tick_size > 0 and bar.volume >= 0
                and facts.limit_down <= bar.low <= bar.close <= bar.high <= facts.limit_up
                and all(p % facts.tick_size == 0 for p in (bar.low,bar.close,bar.high))):
            return dict(missing='PREFIX_NOT_VERIFIED', minutes=amounts)
        room = (bar.high-bar.close if side=='LONG' else bar.close-bar.low) / facts.tick_size
        amounts.append(dict(at=end, available_at=available, source=bar.source_identity,
                            volume=bar.volume, room_ticks=room, tick=facts.tick_size))
    if len({r['tick'] for r in amounts}) != 1:
        return dict(missing='PREFIX_TICK_CHANGED', minutes=amounts)
    first, last = (sum((m['volume'] for m in seq), D(0)) for seq in (amounts[:5], amounts[5:]))
    space = median(m['room_ticks'] for m in amounts)
    return dict(missing=None, minutes=amounts, previous_volume=first, recent_volume=last, room_median=space,
                volume_lower=last<first, space_narrow=space<=1, both=last<first and space<=1)


def book(report, market, ticks, keys):
    check(report['slippage_ticks']==ticks and D(report['fee_factor'])==1, 'COST')
    snapshot = friction.snapshot(report)
    plans = source.plans.check_plans(report,market,(ticks,ticks))
    check(snapshot[0].keys()==keys,'TECHNICAL_REQUESTS')
    return dict(snapshot=snapshot, requests=friction.retry.attempts(report)[2],
                rounds=friction.audit_rounds(report,market,D(1),ticks), plans=plans)


def outcome(key, known, signal, books, market, index):
    orders = [cohort.request_at(b,key,market) for b in books]
    check(all(AT(o['attempt']['known_at'])==known and o['attempt']['evidence']==signal['evidence'] for o in orders),
          'SIGNAL_ORDER_LINK')
    target = quotes.first_active(index,market,key[0],known)
    for order in orders:
        quotes.terminal_order(order,target)
    match = cohort.comparable(*orders)
    observed = [cohort.actual_result(o) for o in orders]
    evidence = dict(actual=observed, first=target, receipts=[o['terminal'] for o in orders],
                    request_ids=[o['attempt'].get('request_id') for o in orders])
    if match != 'PAIRED_FIRST':
        return dict(label=match, quote=None, **evidence)
    minute = market.rows[key[0],target['at']]
    quantity = orders[0]['request']['quantity']
    physical = cohort.symmetric_quote(minute,key[1],quantity)
    label = quotes.classify(*orders,physical)
    if label in LABELS:
        check(physical['size_compatible'] and
              all(o['terminal']['status']==('FILLED' if result=='OPEN' else 'REJECTED')
                  for o,result in zip(orders,observed,strict=True)), 'QUOTE_SIZE_OR_STATUS')
    return dict(label=label, quote=physical, **evidence)


def rate(n,d):
    return None if d==0 else D(n)/D(d)


def grading(rows, positives):
    pos, neg = set(positives), {'BOTH_OPEN'}
    usable = [r for r in rows if r['actual']['label'] in (pos | neg)]
    known = [r for r in usable if not r['history']['missing']]
    npos = sum(r['actual']['label'] in pos for r in usable)
    kpos = sum(r['actual']['label'] in pos for r in known)
    metrics = {}
    for flag in FLAGS:
        counts = Counter((r['history'][flag],r['actual']['label'] in pos) for r in known)
        tp,fp,fn,tn = (counts[k] for k in ((True,True),(True,False),(False,True),(False,False)))
        metrics[flag] = dict(tp=tp,fp=fp,fn=fn,tn=tn,precision=rate(tp,tp+fp),recall=rate(tp,tp+fn),
                             false_positive_rate=rate(fp,fp+tn))
    return dict(total=len(usable), positive=npos, base=rate(npos,len(usable)),
                scored=len(known), scored_positive=kpos, scored_base=rate(kpos,len(known)),
                missing_positive=npos-kpos, missing_negative=len(usable)-len(known)-npos+kpos, flags=metrics)


def strata(rows):
    divisions = {name:defaultdict(list) for name in ('year','contract','side','year_side','contract_side')}
    for r in rows:
        c,s,_ = r['anchor']
        y = str(r['day'].year)
        for name,key in zip(divisions,(y,c,s,y+'/'+s,c+'/'+s),strict=True):
            divisions[name][key].append(r)
    def record(items):
        return dict(primary=grading(items,(quotes.DIRECT,)), all_quote=grading(items,(quotes.DIRECT,'BOTH_OUTSIDE')))
    return dict(overall=record(rows), **{k:{g:record(v) for g,v in sorted(groups.items())}
                                        for k,groups in divisions.items()})


def counterexamples(rows):
    examples = {flag:{} for flag in FLAGS}
    by_value = defaultdict(dict)
    opposite = None
    for row in rows:
        h, label = row['history'], row['actual']['label']
        if h['missing'] or label not in (quotes.DIRECT,'BOTH_OPEN'):
            continue
        positive = label==quotes.DIRECT
        for flag in FLAGS:
            if h[flag] != positive:
                examples[flag].setdefault('miss' if positive else 'false_alarm',row['anchor'])
        key = (*row['anchor'][:2],h['volume_lower'],h['space_narrow'])
        group = by_value[key]
        if opposite is None and positive not in group and (not positive) in group:
            opposite = dict(flag_values=key, anchors=[group[not positive],row['anchor']])
        group.setdefault(positive,row['anchor'])
    return dict(by_flag=examples, same_contract_side_and_flags=opposite)


def analyze(one,two,market,*,expected_direct):
    check(all(one[k]==two[k] for k in ('signals','signal_decisions','terms','factors','proof','scale','arm','mode','protocol'))
          and one['signals']==payload_hash(one['signal_decisions'])
          and one['terms']==market.execution.sources['snapshot'] and not any(r['withheld'] for r in (one,two)),
          'PAIR_INPUTS')
    execution = market.execution
    check(len(execution.rank1_by_day)==783 and (str(min(execution.rank1_by_day)),str(max(execution.rank1_by_day)))==
          ('2023-01-03','2026-03-31'),'MARKET_WINDOW')
    signals = {(s['contract'],s['side'],AT(s['at'])):s for s in one['signal_decisions'] if s['action'].startswith('OPEN_')}
    sessions = session_index(execution.calendar)
    features = {}
    for key,signal in signals.items():
        session = signal_session(sessions,key[0],key[2])
        known = AT(signal['confirmed_at'])
        check(execution.rank1_by_day[session.trading_day]==key[0] and signal['frequency']=='15m','SIGNAL_PHYSICAL')
        features[key] = dict(anchor=key,known_at=known,day=session.trading_day,source=signal['source'],
                             history=history(key,known,session,market.rows))
    history_pin = payload_hash(list(features.values()))
    books = [book(r,market,i,signals.keys()) for i,r in enumerate((one,two),1)]
    index = quotes.clock_index(market)
    rows = [dict(features[k],actual=outcome(k,features[k]['known_at'],signals[k],books,market,index))
            for k in sorted(signals,key=lambda k:k[2])]
    cases = Counter(r['actual']['label'] for r in rows)
    check(cases[quotes.DIRECT]==expected_direct,'SWITCH95_DIRECT')
    return dict(accounts=[payload_hash(one),payload_hash(two)], features=history_pin,
                actual=dict(cases), outcome_pairs=[dict(label=label, actual=a, count=n) for (label,a),n in
                    sorted(Counter((r['actual']['label'],tuple(r['actual']['actual'])) for r in rows).items())],
                missing=dict(Counter(r['history']['missing'] for r in rows if r['history']['missing'])),
                scores=strata(rows), examples=counterexamples(rows), rows=rows)


def study():
    document = source.old.chain.ROOT/'docs/research/subing-original-liquidity96.md'
    fixed, _, _ = document.read_bytes().partition('\n## 结果\n'.encode())
    check(sha256(fixed).hexdigest()==PLAN,'PROTOCOL')
    ex,_,_ = source.old.chain.h.prepare(market_only=True)
    market = friction.retry.Market(ex)
    results = {name:analyze(*(source.old.read(m.OUTPUT/'accounts',m.PINS[t]) for t in (1,2)),
                            market,expected_direct=count)
               for name,m,count in (('89',source.old,59),('92',source.new,67))}
    left,right = ({r['anchor']:r for r in results[k]['rows']} for k in ('89','92'))
    shared = left.keys() & right.keys()
    check(all(left[k]['history']==right[k]['history'] and left[k]['source']==right[k]['source'] for k in shared),
          'SHARED_PREFIX_IDENTITY')
    both = [k for k in shared if left[k]['actual']['label'] in LABELS and right[k]['actual']['label'] in LABELS]
    return _wire(dict(protocol=PLAN, overlap=dict(opportunities=len(shared), primary_outcomes=sum(
        all(r[k]['actual']['label']!='BOTH_OUTSIDE' for r in (left,right)) for k in both),
        paired_quote_outcomes=len(both), same_quote_label=sum(left[k]['actual']['label']==right[k]['actual']['label'] for k in both)),
        models=results))


if __name__=='__main__':
    result = study()
    if sys.argv[1:] != ['--full']:
        for model in result['models'].values():
            model.pop('rows')
    print(json.dumps(result,ensure_ascii=False,sort_keys=True))
