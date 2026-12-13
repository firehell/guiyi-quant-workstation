"""Post-hoc diagnostics only. No label enters a replay or its market inputs."""
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_short54 as short
from scripts.research import subing_adaptive_actions54 as actions

w = short.walk
OUTPUT = w.OUTPUT.parent/'subing-adaptive-55'
PLAN = 'e2a0eb8ce478b52ea71f7253910a87eeced1e33c06cfe77c0af8829eecb75b77'
SHORT = '11275662cb9a6a1dd10b2f0ce4b3b67e0be8b71554aa85613b0ff3de3f7f144a'
VERSION = 'subing_adaptive55_jm15_remove_one_short_trigger_v1'


def check(ok, reason):
    if not ok:
        raise ValueError('AUDIT55_'+reason)


def protocol():
    short.protocol()
    raw = (w.f.ROOT/'docs/research/subing-adaptive-audit55.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PROTOCOL')
    value = short.holding53.read(short.OUTPUT, SHORT)
    groups = value['groups']
    scope = {(n,a,c) for n in w.FOLDS for a in w.ARMS for c in w.f.PROFILES}
    check(value['protocol']==short.PLAN and value['original_index']==short.holding53.INDEX and
          len(groups)==len(scope) and {(g['fold'],g['arm'],g['cost']) for g in groups}==scope, 'SCOPE')
    return groups


class Manager(short.ManagementReplay):
    def __init__(self, source, excluded):
        super().__init__('jm',source.contract,source.sessions,require_p9_handover=True)
        self.excluded = excluded
        self.hits = 0

    def _short(self, frame, adverse):
        bar = frame.bar
        if (bar.contract,bar.frequency,bar.bar_end)==self.excluded:
            self.hits += 1
            return w.base.management.ManagementReplay._short(self,frame,adverse)
        return super()._short(frame,adverse)


def check_removed(audit,change):
    target = (change['contract'],short.AT(change['signal_at']))
    for collection, name in (('direct','signal'), ('changes','signal_at')):
        check(all((x['contract'],short.AT(x[name]))!=target for x in audit[collection]), 'STILL_ACTIVE')


def masked(group, change, ex, tapes, scales):
    n,arm,cost = group['fold'],group['arm'],group['cost']
    target = change['contract'],'15m',short.AT(change['direct_at'][0])
    runner = short.Replay(n,ex,tapes,cost,arm,scales)
    runner.managers = {k: Manager(m,target) for k,m in runner.managers.items()}
    b = runner.book
    runner.policy += ':'+VERSION+':'+PLAN+':'+w.payload_hash(target)
    runner.book = type(b)(w.payload_hash((b.run_id,runner.policy)),b.policy,calendar=b.calendar)
    body = w.audited_report(runner.drive(),arm)
    check(sum(m.hits for m in runner.managers.values())==1, 'NOT_UNIQUE')
    body.update(protocol=PLAN,excluded=target,source=group['candidate'])
    new = short._wire(body)
    old = short.holding53.read(w.OUTPUT/'accounts',group['original'])
    audit = short.compare(old,new,next(r for r in reversed(ex.minutes) if r.active_rank1))
    check_removed(audit,change)
    full = short.holding53.read(short.OUTPUT/'accounts',group['candidate'])
    other = verify_paths(full,new,change)
    digest = w.base.entry.store(OUTPUT/'accounts', new).stem
    return dict(fold=n,arm=arm,cost=cost,account=digest,contract=target[0],signal=change['signal_at'],
                delta=audit['deltas']['net'],net=audit['after']['net'],changed=len(audit['changes']),
                unrelated=other,removed=D(group['deltas']['net'])-audit['deltas']['net'],
                closed_change=D(change['after_net'])-D(change['before_net']))


def study():
    groups = protocol()
    rows = []
    for n in w.FOLDS:
        work = [(g,x) for g in groups if g['fold']==n for x in g['changes']]
        if not work:
            continue
        ex,tapes = w.prepare(n)
        scales = short.training.verdicts(n)
        for g,x in work:
            check(x['kind']=='DIRECT' and any(d['contract']==x['contract'] and d['signal']==x['signal_at']
                  and d['at']==x['direct_at'][0] and short.exit49.SECOND in d['order']['reasons']
                  for d in g['direct']), 'SECOND')
            rows.append(masked(g,x,ex,tapes,scales))
        print(n,len(rows),flush=True)
    return w.base.entry.store(OUTPUT,dict(protocol=PLAN,source=SHORT,rows=rows))


ACTIONS = 'd3a6f1559c36a8323408667cd5810954fc9193d171de78857df2fd622dcbf8cb'


def given_geometry(case):
    """Explain only; replace the geometric finding, never a veto or signed decision."""
    ref = case['technical']['half']
    if ref['first'] in ('UPPER_TIMEFRAME','LOCAL_SLOPE','OTHER_ENTRY_GATE'):
        return ref['action']
    check(ref['first'] in ('GEOMETRY_UNPROVEN','GEOMETRY_FAR','ALL_TECHNICAL_GATES_PASS','OPENING_RANGE'),
          'UNRECOGNIZED_GATE')
    opening = w.base.entry.opening
    action = {'NEAR':'OPEN_'+case['key'][-1],'FAR':'DO_NOT_OPEN'}[case['human_geometry']]
    return opening.qualify_entry(action,opening.RangeDecision(ref['range_reason']))


def cases():
    answers = short.holding53.read(actions.OUTPUT,ACTIONS)
    check(answers['protocol']==actions.PLAN and answers['independent_score'] is None, 'ACTIONS')
    result = []
    for case in answers['cases']:
        if case['status']!='BOUND' or not case['human']['revised']:
            continue
        actual = actions.action_class(case['human']['revised'])
        if actual=='OPEN':
            check(case['human']['revised']=='OPEN_'+case['key'][-1], 'SIDE')
        estimates = {a:t['action_class'] for a,t in case['technical'].items()}
        estimates['given_geometry'] = actions.action_class(given_geometry(case))
        check(actual and all(estimates.values()), 'ACTION')
        result.append(dict(key=case['key'],cases=case['case_ids'],human=actual,geometry=case['human_geometry'],
                           first=case['technical']['half']['first'],estimates=estimates))
    check(len({tuple(r['key']) for r in result})==len(result)==14, 'LABELS')
    scores = {}
    for name in (*actions.ARMS,'given_geometry'):
        exact = sum(r['human']==r['estimates'][name] for r in result)
        binary = sum((r['human']=='OPEN')==(r['estimates'][name]=='OPEN') for r in result)
        scores[name] = dict(exact=exact,binary=binary)
    return dict(rows=result,scores=scores)


def concentration(groups,rows):
    anchors = {(g['arm'],g['cost'],g['fold'],x['contract'],x['signal_at'])
               for g in groups for x in g['changes']}
    check(len(anchors)==len(rows) and anchors==
          {(x['arm'],x['cost'],x['fold'],x['contract'],x['signal']) for x in rows}, 'MISSING_PAIR')
    keys = sorted({k[-2:] for k in anchors})
    results = []
    for a in w.ARMS:
        for c in w.f.PROFILES:
            selected = [g for g in groups if (g['arm'],g['cost'])==(a,c)]
            by_signal = {(r['contract'],r['signal']):D(r['removed']) for r in rows if (r['arm'],r['cost'])==(a,c)}
            total = sum(D(g['deltas']['net']) for g in selected)
            check(len(by_signal)==sum(len(g['changes']) for g in selected), 'REPEATED_SIGNAL')
            remain = [total-by_signal.get(k,D(0)) for k in keys]
            closed = [g['after']['closed'] for g in selected]
            count = sum(x['closed'] for x in closed)
            results.append(dict(arm=a,cost=c,triggered=len(by_signal),delta=total,without=remain,
                                minimum=min(remain),quarterly=sum(D(g['after']['net']) for g in selected)/len(selected),
                                closed=count,per_closed=sum(D(x['total']) for x in closed)/count if count else None))
    return dict(keys=keys,groups=results)


def verify_paths(full, masked_run, change):
    at = short.AT(change['direct_at'][0])
    owner = (change['contract'], 'SHORT', change['signal_at'])
    check(all(full[k]==masked_run[k] for k in ('signals','scale','terms','signal_decisions','factors')), 'INPUT')
    for key,clock in [('fills','fill_at'), ('order_events','at'), ('management','at'), ('daily','at'),
                      ('attempts','at'), ('switches','at')]:
        def prefix(r):
            return short.neutral([x for x in r[key] if short.AT(x[clock])<at],r['run_id'])
        check(prefix(full)==prefix(masked_run),'PREFIX_'+key)

    def paths(r):
        ledger = short.holding53.Ledger(r)
        return {(v.contract,v.side,v.signal_at):short.fill_semantics([v.opening,*v.exits],ledger)
                for v in ledger.rounds.values()}

    before,after = paths(full),paths(masked_run)
    check(set(before)==set(after) and owner in before and before[owner]!=after[owner], 'OWNERS')
    return any(before[k]!=after[k] for k in before if k!=owner)


def evaluate(digest):
    groups = protocol()
    data = short.holding53.read(OUTPUT,digest)
    check(data['protocol']==PLAN and data['source']==SHORT,'STUDY')
    for row in data['rows']:
        r = short.holding53.read(OUTPUT/'accounts',row['account'])
        g, = [g for g in groups if (g['fold'],g['arm'],g['cost'])==(row['fold'],row['arm'],row['cost'])]
        x, = [x for x in g['changes'] if (x['contract'],x['signal_at'])==(row['contract'],row['signal'])]
        full = short.holding53.read(short.OUTPUT/'accounts',g['candidate'])
        check(verify_paths(full,r,x)==row['unrelated'], 'OTHER_TRADES')
        check(r['source']==g['candidate'] and r['protocol']==PLAN and
              r['excluded']==[x['contract'],'15m',x['direct_at'][0]] and D(r['settled_net'])==D(row['net']) and
              D(g['after']['net'])-D(row['net'])==D(row['removed']), 'RECEIPT')
    return w.base.entry.store(OUTPUT,dict(protocol=PLAN,masked=digest,source_actions=ACTIONS,
                                         sensitivity=concentration(groups,data['rows']),diagnostic=cases(),
                                         blind_score=None))


if __name__ == '__main__':
    print(evaluate(study().stem))
