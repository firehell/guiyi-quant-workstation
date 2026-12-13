"""Audit concentration and the single JM2601 antecedent on frozen batch-68 accounts."""
from argparse import ArgumentParser
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_combined68 as group
from scripts.research import subing_adaptive_concentration59 as concentration

j,l,t,f,h,c,w = group.j,group.legs,group.timing,group.legs.f,group.legs.h,group.legs.c,group.legs.w
AT,ZERO = l.AT,D(0)
PLAN = '5f2febb379c43e9ed86c188b11eef08343b57c8f63a3cce5f1eb85b10d3bb4c4'
MAIN,STRESS = group.FIRST,'fca8d7f2cb24bc5a75ed8becad5fd8e67be3b0066e6c68e07ab34c2df36738db'
OUTPUT = f.ROOT/'output/subing-adaptive-69/impact'
ACCOUNTS = {
    (False,1): 'b91390d6964728532d1494f0efad05076977b9e9434413dd128a84e46a779df3',
    (False,2): '2cdcfb79e3b5de885bffcc112430bff4843da23eb2f6dbe2756d14988fdb298b',
    (True,1): 'fa60d9ffc3f313f61d32a2841e7fed30c2f4717f8beae3c2b5d60ebe5ec75f9f',
    (True,2): 'ea095b2941f7e561a0e8d2cba7acf7aca098502508f92ecb34b43990f99cdb37',
}
TARGET = ('JM2601','SHORT','2025-09-26T06:00:00+00:00')
ANTECEDENT = ('JM2601','SHORT','2025-09-23T02:45:00+00:00')
REMOVED = 'WAIT_SINGLE_ANTECEDENT69'


def check(ok, reason):
    if not ok:
        raise ValueError('IMPACT69_'+reason)


def sources():
    raw = (f.ROOT/'docs/research/subing-adaptive-impact69.md').read_bytes()
    head, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(head).hexdigest()==PLAN,'PLAN')
    main,stress = (f.holding.read(group.OUTPUT,x) for x in (MAIN,STRESS))
    proof = f.holding.read(group.OUTPUT,main['proof'])
    timing = f.holding.read(t.OUTPUT,group.DELAY)
    check((main['protocol'],stress['protocol'],stress['source'],stress['timing'],stress['proof'])==
          (group.PLAN,group.EXTRA,MAIN,group.DELAY,main['proof']) and
          (proof['protocol'],timing['protocol'])==(group.PLAN,t.PLAN),'SOURCES')
    return main,stress,proof,timing


def suppress(rows, key):
    at = AT(key[2])
    row = rows[at]
    check((row['contract'],row['side'],row['at'],row['action'])==(key[0],key[1],at,'OPEN_'+key[1]),'SINGLE_ROW')
    out = dict(rows)
    out[at] = dict(row,action=REMOVED,reason=REMOVED,evidence=w.payload_hash((PLAN,key,row['evidence'])))
    return out


def replay(prepared, ticks, source, parent, *, put_back=False):
    refs,late,_,narrow = j.protocol()
    waits,_,_ = j.prove_filter(prepared,j.geometry(refs[1][1]),narrow)
    run = h.Replay(prepared,'rank59','base',late)
    baseline = j.filt.filtered(run.rows,waits)
    frozen = baseline
    at = AT(ANTECEDENT[2])
    if put_back:
        blocked = {AT(row['at']) for row in parent['signal_decisions'] if row['action']==group.WAIT}
        check(len(blocked)==33 and at in blocked,'RESTORE_SOURCE')
        frozen = group.apply_stall(baseline,blocked,group.BOX)
    check(c.short._wire(list(frozen.values()))==parent['signal_decisions'] and run.scale_hash==parent['scale'] and
          parent['slippage_ticks']==ticks,'PARENT')
    run.rows = dict(frozen) if put_back else suppress(frozen,ANTECEDENT)
    if put_back:
        run.rows[at] = baseline[at]
    run.signal_hash = w.payload_hash(list(run.rows.values()))
    run.profile,run.arm = parent['costs'],parent['arm']
    run.policy = parent['version']+':'+PLAN+(':put_back' if put_back else '')
    old = run.book
    ident = w.payload_hash((parent['run_id'],PLAN,source,run.signal_hash))
    run.book = j.boundary.Account(ident,replace(old.policy,slippage_ticks=ticks),calendar=old.calendar)
    after = c.audited_report(run.drive())
    if put_back:
        after['put_back'] = True
    return c.short._wire(dict(after,protocol=PLAN,parent=source,target=ANTECEDENT,slippage_ticks=ticks,fee_factor=D(1)))


def add(total, row):
    total['count'] += 1
    for k in ('net','cash','settlement_mark'):
        total[k] += D(row[k])


def reason(row):
    if row['kind']=='REMOVED':
        return 'DIRECT_WAIT'
    if row['kind']=='CHANGED':
        return 'COMMON_CHANGED_PATH'
    if row['kind'] in ('SAME','NEITHER'):
        return 'UNCHANGED_ECONOMICS'
    check(row['kind'] in ('LOST','UNLOCKED'),'DIFFERENCE_CLASS')
    failed = row['after'] if row['kind']=='LOST' else row['before']
    if failed.startswith('P7_'):
        return 'P7'
    if failed in ('SAME_CLOCK_CHANGE_OR_OCCUPIED','TIMING61_OTHER_EXPOSURE_OR_EXIT_PENDING'):
        return 'OCCUPIED_OR_SAME_CLOCK'
    if failed=='SLIPPAGE_OUTSIDE_BAR':
        return 'QUOTE_OUTSIDE_MINUTE'
    return 'OTHER_'+failed


def concentration_table(rows, quarters, net):
    def empty():
        return dict(count=0,net=ZERO,cash=ZERO,settlement_mark=ZERO)
    groups,months = defaultdict(empty),defaultdict(empty)
    unique = set()
    for row in rows:
        key = tuple(row['key'])
        check(key not in unique,'PIVOT_IDENTITY')
        unique.add(key)
        add(groups[reason(row)],row)
        add(months[key[0]],row)
    check(sum(x['net'] for x in groups.values())==sum(x['net'] for x in months.values())==net and
          len(quarters)==13 and sum(x['net'] for x in quarters)==net,'SUM')
    positive = sorted((r for r in rows if D(r['net'])>0),key=lambda r:(-D(r['net']),r['key'][2],r['key'][0]))
    return dict(net=net,groups=dict(groups),top=positive[:3],without_best=net-D(positive[0]['net']) if positive else net,
                without_top3=net-sum((D(x['net']) for x in positive[:3]),ZERO),
                monthly={k:dict(row,without=net-row['net']) for k,row in sorted(months.items())},
                quarterly=[dict(q,without=net-q['net']) for q in quarters])


def load_cases(main,stress,timing):
    for name in ('first1','first2','delayed1','delayed2','first22'):
        if name=='first22':
            x = main['results']['2']
            source,candidate = (x['accounts'][a]['account'] for a in ('base','stall'))
            dest = j.OUTPUT
            expected = x['changes']['base_stall']
            coords = 2,2
        else:
            x = stress['results'][name]
            source,candidate = x['parent'],x['account']
            check(source==timing['accounts'][name[:-1]][name[-1]],'TIME_PARENT')
            dest = j.OUTPUT if name=='first1' else t.OUTPUT if name.startswith('delayed') else l.OUTPUT
            expected = dict(x['impact'],quarters=x['quarters'])
            coords = int(name[-1]),1
        a,b = (f.holding.read(directory/'accounts',digest) for directory,digest in
               ((dest,source),(group.OUTPUT,candidate)))
        yield name,coords,(source,candidate),(a,b),expected


def technical_differences(old,new):
    after = []
    for a,b in zip(old['signal_decisions'],new['signal_decisions'],strict=True):
        if a!=b:
            check(all(a[k]==b[k] for k in ('at','confirmed_at','contract','side','source')),'TECHNICAL_CLOCK')
            after.append((a['contract'],a['side'],a['at']))
    return after


def focus_state(report, rounds, risk, market, ticks, begin):
    key = TARGET[:2]+(AT(TARGET[2]),)
    snap = f.snapshot(report)
    state = t.t.state(key,snap,rounds.get(key),market,ticks)
    state['plan'] = snap[0][key]
    state['p7'] = risk['blocked'].get(key)
    state['round'] = list(rounds[key].legs) if key in rounds else []
    anchor = ANTECEDENT[:2]+(AT(ANTECEDENT[2]),)
    state['antecedent_fills'] = list(rounds[anchor].legs) if anchor in rounds else []
    state['prior_closed'] = sorted((dict(key=k,net=r.realized,at=AT(r.legs[-1]['fill_at'])) for k,r in rounds.items()
                                    if r.path.closed and begin<AT(r.legs[-1]['fill_at'])<key[2]),key=lambda x:x['at'])
    state['prior_halts'] = [x for x in risk['halts'] if begin<x['at']<key[2]]
    state['prior_recoveries'] = [x for x in risk['recoveries'] if begin<AT(x['evidence']['known_at'])<key[2]]
    state['positions_at_signal'] = [(k,r.path.quantity(key[2])) for k,r in rounds.items()
                                    if r.path.entered<=key[2] and r.path.quantity(key[2])>0]
    return state


def first_fill_difference(a,b):
    def grouped(report):
        rows = defaultdict(list)
        for x in report['fills']:
            rows[x['fill_at']].append({k:x[k] for k in ('contract','side','action','price','quantity','gross','fee')})
        return rows
    before,after = grouped(a),grouped(b)
    return next((dict(at=k,base=before[k],candidate=after[k]) for k in sorted(before.keys()|after.keys())
                 if before[k]!=after[k]),None)


def close_anchor(before, after):
    key = AT(TARGET[2])
    return max(AT(x.legs[-1]['fill_at']) for k,x in before.items() if x.path.closed and x.realized>ZERO and
               AT(x.legs[-1]['fill_at'])<key and k in after and after[k].shape==x.shape and after[k].realized==x.realized)


def case_stats(name, coords, reports, expected, proof, market):
    a,b = reports
    check([a['signal_decisions'],b['signal_decisions']]==[proof['rows'][k] for k in ('base','stall')],'TAPE')
    changed = technical_differences(a,b)
    check(len(changed)==33 and set(changed)=={tuple(x['key']) for x in expected['rows'] if x['kind']=='REMOVED'},'WAIT_SET')
    rounds = [l.audit_rounds(r,market,coords) for r in reports]
    delta = group.attribute(*zip(reports,rounds,strict=True),market,coords[0])
    for k in ('rows','net','cash','settlement_mark','direct','other','groups','p7'):
        check(c.short._wire(delta[k])==expected[k],'SOURCE_'+k)
    actual_risk = [l.frag.recognize_risk(r,x) for r,x in zip(reports,rounds,strict=True)]
    quarterly = [t.t.metrics(r,market.execution,market)['quarters'] for r in reports]
    q = [dict(end=x['end'],net=y['net']-x['net']) for x,y in zip(*quarterly,strict=True)]
    check(c.short._wire([item['net'] for item in q])==expected.get('quarters',dict(deltas=[]))['deltas'],'QUARTER_SOURCE')
    start = close_anchor(*rounds)
    table = concentration_table(delta['rows'],q,delta['net'])
    return dict(concentration=table,initial_signal_change=changed[0],first_fill_change=first_fill_difference(a,b),
                close_anchor=start, focus=[focus_state(r,x,risk,market,coords[0],start) for r,x,risk in
                                          zip(reports,rounds,actual_risk,strict=True)],kept=name)


def check_replay(parent, after, digest, ticks, market, *, base_report=None):
    check((after['protocol'],after['parent'],tuple(after['target']),after['slippage_ticks'])==
          (PLAN,digest,ANTECEDENT,ticks),'REPLAY_REPORT')
    initial = {AT(r['at']):dict(r,at=AT(r['at'])) for r in parent['signal_decisions']}
    if base_report is None:
        expected = suppress(initial,ANTECEDENT)
        changed = 'REMOVED'
    else:
        row, = (r for r in base_report['signal_decisions'] if (r['contract'],r['side'],r['at'])==ANTECEDENT)
        at = AT(row['at'])
        check(after.get('put_back') and initial[at]['action']==group.WAIT and row['action']=='OPEN_'+ANTECEDENT[1],
              'PUT_BACK_ROW')
        expected = dict(initial)
        expected[at] = dict(row,at=at)
        changed = 'ADDED'
    full_rows = c.short._wire(list(expected.values()))
    j.verify_report(after,parent,full_rows,market)
    check(technical_differences(parent,after)==[ANTECEDENT],'SINGLE_CHANGE')
    cutoff = AT(ANTECEDENT[2])+l.base.p9.TICK
    for label in ('fills','order_events','attempts','daily','management','switches','recoveries','day_loss_triggers'):
        check(c.short.neutral(concentration.prior(parent,label,cutoff),parent['run_id'])==
              c.short.neutral(concentration.prior(after,label,cutoff),after['run_id']),'PREFIX_'+label)
    rounds = [l.audit_rounds(r,market,(ticks,ticks)) for r in (parent,after)]
    j.boundary.boundary_check(after,market,rounds[1])
    l.check_plans(after,market,(ticks,ticks))
    risk = [l.frag.recognize_risk(r,x) for r,x in zip((parent,after),rounds,strict=True)]
    start = close_anchor(*rounds)
    both = [focus_state(r,x,y,market,ticks,start) for r,x,y in zip((parent,after),rounds,risk,strict=True)]
    delta = group.attribute((parent,rounds[0]),(after,rounds[1]),market,ticks)
    check([tuple(c.short._wire(x['key'])) for x in delta['rows'] if x['kind']==changed]==[ANTECEDENT],'SINGLE_CHANGED')
    final = t.t.metrics(after,market.execution,market)
    return dict(parent=digest,account=w.payload_hash(after),impact=delta,baseline=D(parent['settled_net']),
                stats=final,focus=both,first_fill_change=first_fill_difference(parent,after))


def cached_replay(prepared, ticks, source, report, *, put_back, rerun):
    digest = ACCOUNTS[put_back,ticks]
    if rerun:
        raw = replay(prepared,ticks,source,report,put_back=put_back)
        check(w.payload_hash(raw)==digest,'IDENTITY_DRIFT')
        l.base.entry.store(OUTPUT/'accounts',raw)
        return raw
    return f.holding.read(OUTPUT/'accounts',digest)


def study(*, rerun=False):
    main,stress,proof,timing = sources()
    prepared = h.prepare(market_only=True)
    market = f.retry.Market(prepared[0])
    coverage,replays,put_back = {},{},{}
    for name,coords,ids,reports,expected in load_cases(main,stress,timing):
        coverage[name] = dict(accounts=ids,**case_stats(name,coords,reports,expected,proof,market))
        if name in ('first1','first22'):
            ticks = coords[0]
            new = cached_replay(prepared,ticks,ids[0],reports[0],put_back=False,rerun=rerun)
            replays[name] = check_replay(reports[0],new,ids[0],ticks,market)
            back = cached_replay(prepared,ticks,ids[1],reports[1],put_back=True,rerun=rerun)
            put_back[name] = check_replay(reports[1],back,ids[1],ticks,market,base_report=reports[0])
    return l.base.entry.store(OUTPUT,dict(protocol=PLAN,sources=(MAIN,STRESS),cases=coverage,replays=replays,put_back=put_back))


if __name__=='__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--rerun',action='store_true',help='rebuild all four account tapes and verify their frozen hashes')
    print(study(rerun=parser.parse_args().rerun))
