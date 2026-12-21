"""Evaluate the full, previously implemented long-management chain on the opened folds."""
from dataclasses import asdict, replace
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_walk51 as w
from scripts.research import subing_adaptive_training51 as training
from scripts.research import subing_adaptive_report51 as ref

base = w.base
management = base.management
rules = management.rules
review = rules.longs.prior
OUTPUT = w.f.ROOT/'output/subing-adaptive-54/long'
PLAN = 'beb66ee5c537aca1998cbbf30e512b346202ffda0103adf4758f9b1a43e18502'
VERSION = 'subing_adaptive54_full_long31_v1'


def check(ok, code):
    if not ok:
        raise ValueError('LONG54_'+code)


def protocol():
    w.protocol()
    raw = (w.f.ROOT/'docs/research/subing-adaptive-long54.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    for digest in (review.OWNER_SHA, rules.longs.OWNER_SHA, rules.OWNER_SHA):
        source = w.f.ROOT/'output/subing-original-owner-review'/(digest+'.txt')
        check(sha256(source.read_bytes()).hexdigest()==digest,'RULE_RECORD')
    return w.f.matched.read(w.OUTPUT,ref.MATRIX)['results']


class Management(management.ManagementReplay):
    _apply_long_fill = staticmethod(rules.apply_jm_research_fill)

    def _decide_long(self, state, frame, cross, previous, current, options, suppress_handover):
        bar = frame.exit
        check((bar.contract,bar.frequency,bar.bar_end,bar.confirmed_at,bar.close,bar.ema21)==
              (current.contract,current.frequency,current.end,current.known_at,current.close,current.ema),
              'CURRENT_BAR')
        # During a P9 denial only the tentative transition is suppressed.
        if suppress_handover:
            state = replace(state,holding_progress=replace(state.holding_progress,
                                                          qualified_run=0,handover_blocked=True))
        if rules.strict_ema_breach('LONG',bar):
            frame = replace(frame,gross_floating=None,mark_at=None)
        proof = review.B16Separation(bar,current.low,current.source)
        return rules.advance_jm_research(state,frame,previous_confirmed_at=previous.known_at,
                                        adverse_macd=cross,b16_separation=proof,owner_sha=review.OWNER_SHA,
                                        **options).decision


class Replay(w.Replay):
    def __init__(self,n,execution,tapes,cost,arm,scales):
        super().__init__(n,execution,tapes,cost,arm,scales,training.POLICY)
        self.managers = {k:Management('jm',k,m.sessions,require_p9_handover=True) for k,m in self.managers.items()}
        self.policy += ':' + VERSION + ':' + PLAN
        b = self.book
        self.book = type(b)(w.payload_hash((b.run_id,self.policy)), b.policy, calendar=b.calendar)


def study(n):
    groups = protocol()[str(n)]['groups']
    ex, tapes = w.prepare(n)
    scales = training.verdicts(n)
    ids = {}
    for arm in w.ARMS:
        for cost in w.f.PROFILES:
            parent = groups[arm][cost]['account']
            old = w.f.matched.read(w.OUTPUT/'accounts',parent)
            run = Replay(n,ex,tapes,cost,arm,scales)
            check(run.signal_hash==old['signals'] and run.scale_hash==old['scale'], 'SIGNALS')
            report = w.audited_report(run.drive(),arm)
            report.update(parent=parent,management_protocol=PLAN)
            key = base.entry.store(OUTPUT/'accounts',report).stem
            ids[n,arm,cost] = key
            print(n,arm,cost,key,flush=True)
    return ids


def given_long():
    """Feed the earlier conditional account's exact receipts to the new adapter."""
    from scripts.research import subing_original_holding30 as h
    origin = h.prior.B16_OPEN
    old = h.GivenLong(h.longs._prepared(),origin,'B20',b16=True).drive(
        through=h.B20_TRIGGER+h.timedelta(minutes=1))
    first, *later = old.account.fills
    check([(x.action,x.quantity) for x in old.account.fills] ==
          [('OPEN',4),('REDUCE',1),('REDUCE',1),('CLEAR',2)], 'GIVEN_FILLS')
    ex, tapes = w.prepare(8)
    m = Management('jm',first.contract,(s for d in ex.calendar if d.contract==first.contract for s in d.sessions),require_p9_handover=True)
    tape = tapes[first.contract]
    _, start = tape.pair('15m',origin)
    m.queue(management.EntryIntent(first.decision_id,'jm',first.contract,'LONG',start.known_at,
                                   '15m',start.end,start.trading_day))
    m.receive(first)
    events = []
    for row in old.management:
        previous, bar = tape.pair('15m',row['at'])
        check((previous.low,bar.close,bar.ema,m.state.quantity)==
              (row['previous_low'],row['close'],row['ema21'],row['quantity']), 'GIVEN_BAR')
        result = m.completed(previous,bar)
        check(list(result['reasons'])==row['reasons'] and bool(result['exit'])==bool(row['exit']), 'GIVEN_ACTION')
        receipt = None
        if result['exit']:
            receipt = later.pop(0)
            intent = result['exit']
            check((receipt.decision_id,receipt.action,receipt.quantity)==
                  (intent.intent_id,intent.action,intent.quantity) and receipt.fill_at>intent.confirmed_at,
                  'GIVEN_RECEIPT')
            m.receive(receipt)
        events.append(dict(at=bar.end,reasons=result['reasons'],receipt=receipt and asdict(receipt),
                           remaining=m.state.quantity))
    check(not later and not m.state.quantity and not m.pending and len(events)==4, 'GIVEN_TERMINAL')
    return dict(origin=origin,entry=asdict(first),events=events,autonomous_entry=False)


def project(rows, ignored):
    return [{k:v for k,v in row.items() if k not in ignored} for row in rows]


def differences(old, new):
    fields = {'fills':('decision_id','fill_id'), 'attempts':('request_id',),
              'management':('reasons','status'), 'order_events':('decision_id','reason')}
    result = [key for key, ignored in fields.items() if project(old[key],ignored)!=project(new[key],ignored)]
    result.extend(key for key in ('daily','gross','fees','minute_drawdown','settled_net','ending_lots',
                                  'pending_orders') if old[key]!=new[key])
    changed = []
    if 'management' not in result:
        for after,before in zip(new['management'],old['management'],strict=True):
            if after!=before:
                changed.append(dict(contract=after['contract'],at=after['at'],frequency=after['frequency'],
                                    statuses=(before['status'],after['status']),
                                    before=before['reasons'],after=after['reasons']))
    return result, changed


def evaluate(ids):
    matrix = protocol()
    expected = {(n,a,c) for n in w.FOLDS for a in w.ARMS for c in w.f.PROFILES}
    check(set(ids)==expected and len(set(ids.values()))==len(expected)==48,'MATRIX')
    results, runs = [], set()
    for n in w.FOLDS:
        ex = w.execution.read_fold(w.TERMS[n])
        end = next(r for r in reversed(ex.minutes) if r.active_rank1)
        for a in w.ARMS:
            for c in w.f.PROFILES:
                parent = matrix[str(n)]['groups'][a][c]['account']
                digest = ids[n,a,c]
                old = w.f.matched.read(w.OUTPUT/'accounts',parent)
                r = w.f.matched.read(OUTPUT/'accounts',digest)
                check((r['fold'],r['arm'],r['costs'],r['parent'],r['management_protocol'],r['version'])==
                      (n,a,c,parent,PLAN,old['version']+':'+VERSION+':'+PLAN) and
                      r['run_id']==w.payload_hash((old['run_id'],r['version'])) and r['run_id'] not in runs,
                      'IDENTITY')
                runs.add(r['run_id'])
                check(all(old[k]==r[k] for k in ('protocol','terms','fold_sha','minute_count','signals','scale',
                                                 'factors','signal_decisions','withheld','switches')) and
                      w.payload_hash(r['signal_decisions'])==r['signals'] and
                      [x['day'] for x in old['daily']]==[x['day'] for x in r['daily']] and
                      all(D(x['settlement'])==ex.settlement[w.tapes.DAY(x['day'])] for x in r['daily']), 'INPUT')
                before,after = w.inspect(old,end),w.inspect(r,end)
                diff, changes = differences(old,r)
                results.append(dict(fold=n,arm=a,cost=c,parent=parent,account=digest,changed=diff,
                                    reasons=changes,before=before,after=after,blockers=w.blockers(after),
                                    legs=len(r['fills']),managed=len(r['management'])))
    return base.entry.store(OUTPUT,dict(version=VERSION,plan=PLAN,reference=ref.MATRIX,results=results,
                                       given=given_long(),independent_score=None))


if __name__ == '__main__':
    keys = {}
    for number in w.FOLDS:
        keys.update(study(number))
    print(evaluate(keys))
