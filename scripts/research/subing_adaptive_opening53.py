"""Replay the two previously indistinguishable opening hypotheses on eight JM quarters."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_discipline49 as opening
from scripts.research import subing_adaptive_report51 as reference
from scripts.research import subing_adaptive_training51 as training
from scripts.research import subing_original_risk34 as hypotheses

w = reference.w
f = w.f
OUTPUT = f.ROOT/'output/subing-adaptive-53/opening'
PLAN = '215d192621e880ec8bc5bce2b7aac0a55f40b09253249e1cada19d1448fee531'
VERSION = 'subing_adaptive53_p18_jm15_long_recheck_v1'
RISE, BOTH = POLICIES = hypotheses.POLICIES[1:]


def check(ok, code):
    if not ok:
        raise ValueError('OPENING53_'+code)


def protocol():
    w.protocol()
    opening.check_plan()
    raw = (f.ROOT/'docs/research/subing-adaptive-opening53.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    parent = f.matched.read(w.OUTPUT,reference.MATRIX)
    check(parent['protocol']==w.PLAN and parent['version']==w.VERSION, 'SOURCE')
    return parent['results']


def interpretations(op):
    decision = opening.p18.OpeningDecision(op['reason'],price_delta=op['price_delta'])
    flags = hypotheses.opening_checks(decision)
    check(flags['p17_only']==(op['p17_reason']=='P17_RANGE_EXIT_CONFIRMED')
          and flags[BOTH] == op['allow'] and (not flags[BOTH] or flags[RISE]), 'ORDER')
    if flags[RISE] != flags['p17_only']:
        check(op['p17_reason']=='P18_UNPROVEN' and op['side']=='LONG' and op['price_delta']>0
              and not op['turnover_gaps'] and len(op['checked'])==2 and
              op['checked'][0]<op['checked'][1]==op['at'] and op['vwap_delta'] is not None, 'ELIGIBILITY')
    return flags


def overlay(row, op, policy):
    check((row['at'],row['confirmed_at'],row['contract'],row['side'],row['range_reason'])==
          (op['at'],op['known_at'],op['contract'],op['side'],op['p17_reason'])
          and op['source'] and policy in POLICIES, 'BINDING')
    flags = interpretations(op)
    if not flags[policy] or row['action']!='WAIT_OPENING_RANGE':
        return row
    check(row['before_range']=='OPEN_LONG' and row['aligned'] and row['geometry']=='NEAR', 'TECHNICAL')
    return dict(row,action='OPEN_LONG', range_reason='P18_'+policy.upper(), opening_source=op['source'],
                evidence=w.payload_hash((row['evidence'],op['source'],policy,PLAN)))


def base_account(n,arm,cost,old):
    key = old[str(n)]['groups'][arm][cost]['account']
    r = f.matched.read(w.OUTPUT/'accounts',key)
    check((r['fold'],r['arm'],r['costs'],r['terms'],r['fold_sha'],r['protocol']) ==
          (n,arm,cost,w.TERMS[n],w.FOLDS[n],w.PLAN) and r['signals']==w.payload_hash(r['signal_decisions']),'ACCOUNT')
    return key,r


def new_attempts(r, times):
    by_time = {f.clock(x['at']):x for x in r['attempts']}
    fills = {x['decision_id']:x for x in r['fills'] if x['action']=='OPEN'}
    records = []
    for at in times:
        attempt = by_time[at]
        fill = fills.get(attempt.get('request_id'))
        if fill:
            check(f.clock(attempt['known_at'])<f.clock(fill['fill_at']) and
                  fill['contract']==attempt['contract'] and fill['side']==attempt['side']=='LONG','CAUSAL_FILL')
        records.append(dict(at=at,status=attempt['status'],fill_at=fill['fill_at'] if fill else None,
                            price=fill['price'] if fill else None, quantity=fill['quantity'] if fill else 0))
    return records


class Replay(w.Replay):
    def attempt(self, minute, row, changed):
        b = self.book
        halted = dict(b.risk.halted_products).get('jm')
        seen = len(b.reviews)
        super().attempt(minute,row,changed)
        if len(b.reviews)>seen:
            evidence, allowed = list(b.reviews.values())[-1]
            op = self.opinions[row['at']]
            check(allowed is True and len(b.reviews)==seen+1 and halted is not None and halted<op['trading_day']
                  and interpretations(op)[self.hypothesis] and evidence.contract==row['contract']
                  and evidence.bar_end==row['at'] and evidence.source_identity==w.payload_hash(
                      (w.base.entry.POLICY,row,minute.execution.bar.source_identity)), 'RECOVERY')
            self.checked.append(row['at'])


def run(n,ex,tapes,scales,arm,cost,ops,policy,original,original_id):
    runner = Replay(n,ex,tapes,cost,arm,scales,training.POLICY)
    check(runner.signal_hash==original['signals'] and runner.scale_hash==original['scale']
          and runner.rows.keys()==ops.keys(), 'SIGNALS')
    added = []
    for at,row in runner.rows.items():
        changed = overlay(row,ops[at],policy)
        if changed is not row:
            added.append(at)
            runner.rows[at] = changed
    if not added:
        return original_id,[],original
    runner.checked,runner.opinions,runner.hypothesis = [],ops,policy
    runner.signal_hash = w.payload_hash(list(runner.rows.values()))
    runner.policy += ':'+':'.join((VERSION,policy,PLAN))
    old = runner.book
    run_id = w.payload_hash((old.run_id,runner.policy,runner.signal_hash))
    runner.book = type(old)(run_id,old.policy,calendar=old.calendar)
    report = w.audited_report(runner.drive(),arm)
    report.update(opening_protocol=PLAN, hypothesis=policy, parent=original_id,
                  recovery_checks=runner.checked,added=added)
    key = w.base.entry.store(OUTPUT/'accounts', report).stem
    return key,added,f.matched.read(OUTPUT/'accounts',key)


def study(n):
    parent = protocol()
    ex,tapes = w.prepare(n)
    scales = training.verdicts(n)
    ops = opening.checked_opinions(ex,(p.item for p in tapes.values()),{k:p.identity for k,p in tapes.items()})
    end = next(m for m in reversed(ex.minutes) if m.active_rank1)
    results, flags = {}, []
    for at, op in ops.items():
        flags.append(dict(**op,checks=interpretations(op)))
    for arm in w.ARMS:
        results[arm] = {}
        for cost in f.PROFILES:
            parent_id, old = base_account(n,arm,cost,parent)
            groups = {}
            for policy in POLICIES:
                digest,added,report = run(n,ex,tapes,scales,arm,cost,ops,policy,old,parent_id)
                check([r['day'] for r in report['daily']]==[r['day'] for r in old['daily']]
                      and report['factors']==old['factors'] and report['minute_count']==old['minute_count']
                      and (digest==parent_id)==(not added),'REPLAY_SCOPE')
                summary = w.inspect(report,end)
                groups[policy] = dict(account=digest,reused=digest==parent_id,parent=parent_id,
                    attempts=new_attempts(report,added),new_recoveries=[t for t in report.get('recovery_checks',[])
                       if f.clock(t) in added],signal_hash=report['signals'],metrics=summary,
                    blockers=w.blockers(summary),difference=summary['net']-D(old['settled_net']))
            check({x['at'] for x in groups[BOTH]['attempts']}<={x['at'] for x in groups[RISE]['attempts']},'SUBSET')
            results[arm][cost]=groups
        for policy in POLICIES:
            check(len({r[policy]['signal_hash'] for r in results[arm].values()})==1,'COST_DEPENDENCE')
    body = dict(protocol=PLAN,parent=reference.MATRIX,fold=n,opinions=flags,results=results)
    digest = w.base.entry.store(OUTPUT/'folds',body).stem
    print(n,digest,flush=True)
    return digest


def contrast(n, opinion, series):
    """For disputed actions only, reproduce the two prices and cumulative VWAP from their prefixes."""
    at, key = f.clock(opinion['at']), opinion['contract']
    day = opening.date.fromisoformat(opinion['trading_day'])
    if n not in series:
        series[n] = w.prepare(n)
    ex, physical = series[n]
    check(ex.rank1_by_day[day]==key,'CONTRAST_CONTRACT')
    calendar, = [t.sessions for t in ex.calendar if t.contract==key and t.sessions[0].trading_day==day]
    packet, = [p for p in ex.turnover_packets if p['day']==str(day)]
    minutes = [m for m in ex.minutes if m.active_rank1 and m.execution.bar.trading_day==day]
    tape = w.base.entry.Tape(physical[key].item)
    proof = opening._day(key,day,calendar,minutes,tape.days[str(day)],packet)
    bars = [r for r in proof.closes if r.ended_at<=at][-2:]
    means = [r for r in proof.vwap if r.ended_at<=at][-2:]
    check(len(bars)==len(means)==2 and bars[-1].ended_at==at and
          [b.ended_at for b in bars]==[f.clock(t) for t in opinion['checked']] and
          bars[1].close-bars[0].close==D(opinion['price_delta']) and
          means[1].value-means[0].value==D(opinion['vwap_delta']), 'DELTA')
    return [dict(ended=b.ended_at,close=b.close,vwap=m.value,above=b.close>m.value,
                 price_source=b.source,vwap_source=m.source) for b,m in zip(bars,means,strict=True)]


def evaluate(ids):
    old = protocol()
    check(ids.keys()==w.FOLDS.keys() and len(set(ids.values()))==len(ids),'FOLDS')
    all_times, choices, panels, details = set(),Counter(),{},{}
    for n in sorted(ids):
        data = f.matched.read(OUTPUT/'folds',ids[n])
        check((data['protocol'],data['parent'],data['fold'])==(PLAN,reference.MATRIX,n),'IDENTITY')
        opinions = {o['at']:o for o in data['opinions']}
        check(len(opinions)==len(data['opinions']) and not all_times.intersection(opinions),'DUPLICATE')
        all_times.update(opinions)
        choices.update(o['reason'] for o in opinions.values())
        for a in w.ARMS:
            for cost in f.PROFILES:
                original,br = base_account(n,a,cost,old)
                check(opinions.keys()=={t['at'] for t in br['signal_decisions']},'UNIVERSE')
                for policy in POLICIES:
                    r = data['results'][a][cost][policy]
                    check(r['parent']==original and (r['account']==original)==r['reused']==(not r['attempts']),'PARENT')
                    account = br if r['reused'] else f.matched.read(OUTPUT/'accounts',r['account'])
                    if not r['reused']:
                        check((account['parent'],account['opening_protocol'],account['hypothesis']) ==
                              (original,PLAN,policy) and account['added']==[x['at'] for x in r['attempts']],'NEW_ACCOUNT')
                    check(r['signal_hash']==account['signals']==w.payload_hash(account['signal_decisions']) and
                          D(r['metrics']['net'])==D(account['settled_net'])==D(br['settled_net'])+D(r['difference']),
                          'ACCOUNT_SUM')
                    for x in r['attempts']:
                        op = opinions[x['at']]
                        if op['checks'][RISE]!=op['checks'][BOTH]:
                            if x['at'] not in details:
                                details[x['at']]=dict(fold=n,contract=op['contract'],day=op['trading_day'],
                                                      pair=contrast(n,op,panels),accounts={})
                            details[x['at']]['accounts'][a+'_'+cost]=x
    check(len(all_times)==806,'SCOPE')
    return w.base.entry.store(OUTPUT, dict(protocol=PLAN,source=reference.MATRIX,folds={str(k):ids[k] for k in sorted(ids)},
                                          opinions=choices,contrasts=details))


if __name__ == '__main__':
    print(evaluate({n:study(n) for n in w.FOLDS}))
