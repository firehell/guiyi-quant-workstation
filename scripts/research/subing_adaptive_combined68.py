"""Two entry changes, the same risk model and executable clock on all four arms."""
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_width63 as pair
from scripts.research import subing_adaptive_level68 as level
from scripts.research import subing_adaptive_stall68 as stall
from scripts.research import subing_adaptive_legs66 as legs
from scripts.research import subing_adaptive_liquidity68 as timing

j,grid,wire = pair.joint,pair.grid,pair.wire
PLAN = '2c9f5c403c6e3594203882236aa52d0c2706fef0d9b03b59d63b6b299a02ff60'
OUTPUT = level.OUTPUT.parent/'combined'
ARMS = ('base','level','stall','both')
WAIT = 'WAIT_68_DUAL_CROSS_INSIDE_PRIOR_30M'
BOX = stall.MARKET
MARKET = '3556aff14b46393cc483b79a76047a978010440400cce440b2bdff90a76c9905'


def check(value,why):
    if not value:
        raise ValueError('COMBINED68_'+why)


def apply_stall(rows, blocked, digest):
    check(blocked<=rows.keys(),'STALL_CLOCK')
    updated = dict(rows)
    for t in blocked:
        row = rows[t]
        check(t==row['at'] and t.utcoffset() is not None,'IDENTITY')
        if row['action'].startswith('OPEN_'):
            check(row['action']=='OPEN_'+row['side'] and row['range_reason']=='P17_RANGE_EXIT_CONFIRMED',
                  'OPEN_GATE')
            updated[t] = dict(row,prior_action=row['action'],prior_reason=row['reason'],action=WAIT,
                              reason=WAIT,evidence=pair.w.payload_hash((PLAN,row['evidence'],digest,t)))
    return updated


def freeze(run, waits):
    level._check_plan()
    blocked = stall.blocked()
    box = pair.read(stall.OUTPUT,BOX)
    check(pair.w.payload_hash(box['contracts'])==level.coverage.PHYSICAL,'PHYSICAL_SET')
    proof = pair.read(level.OUTPUT,MARKET)
    check((proof['protocol'],proof['policy'],proof['archives'])==
          (level.PLAN,level.POLICY,level.coverage.PHYSICAL),'LEVEL')
    strict = pair.read(pair.original.OUTPUT,pair.original.SEALED)['rows']
    models = {k:level.LevelTape(t.rows['15m'],contract=k,frequency='15m') for k,(t,_) in run.segments.items()}
    candidate,scales = {},{}
    for (at,prior),witness,rule,b in zip(run.rows.items(),proof['rows'],strict,box['targets'],strict=True):
        key,cross = prior['contract'],run.crosses[at]
        ref = run.segments[key][0].judge(cross)
        scale = models[key].evaluate(cross)
        row = pair.w.f.apply_rules(ref,cross,scale=scale)
        check(all(wire(row[k])==b[k] for k in ('at','contract','source','side','confirmed_at'))
              and b['trading_day']==cross['trading_day'] and (at in blocked)==(b['result']==stall.IN_RANGE),
              'STALL_BINDING')
        check(wire(scale)==witness['scale'] and wire(row)==witness['technical'],'SIGNAL_PARITY')
        check(all(prior[k]==row[k] for k in ('higher','range_exit','range_reason','at','side','source','contract'))
              and (key,row['side'],row['source'],at.isoformat())==
              (rule['contract'],rule['side'],rule['source'],rule['at']),'BINDING')
        if rule['action']=='DO_NOT_OPEN':
            check(row['action']==rule['action'] and row['reason']==rule['reason'],'VETO')
        if row['action'].startswith('OPEN_'):
            check(rule['gap']=='D3' and row['geometry']=='NEAR' and row['range_reason']=='P17_RANGE_EXIT_CONFIRMED',
                  'ADMISSION')
        candidate[at] = row
        scales[key,at] = scale
    scale = pair.w.payload_hash([scales[k] for k in sorted(scales)])
    check(scale==proof['scale_hash'] and pair.w.payload_hash(list(candidate.values()))==proof['signal_hash']
          and len(candidate)==1379,'MARKET')
    rows = dict(base=j.filt.filtered(run.rows,waits),level=j.filt.filtered(candidate,waits))
    rows['stall'] = apply_stall(rows['base'],blocked,BOX)
    rows['both'] = apply_stall(rows['level'],blocked,BOX)
    hashes = dict(base=run.scale_hash,level=scale,stall=run.scale_hash,both=scale)
    seal = pair.store(OUTPUT,dict(protocol=PLAN,source=pair.PARENT,level=MARKET,stall=BOX,scales=hashes,
                                  rows={k:list(v.values()) for k,v in rows.items()}))
    return rows,hashes,seal.stem


def setup():
    text = (level.ROOT/'docs/research/subing-adaptive-combined68.md').read_bytes()
    check(sha256(text.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    context = pair.setup(freeze)
    check(pair.read(level.OUTPUT,MARKET)['snapshot']==context[0][0].sources,'SNAPSHOT')
    for t in pair.COSTS:
        parent = context[3]['joint',t][1]
        check(parent['scale']==context[-2]['base'] and
              parent['signal_decisions']==wire(list(context[4]['base'].values())),'CONTROL')
    return context


def trial(arm):
    check(arm in ARMS[1:],'ARM')
    return pair.Trial(OUTPUT,PLAN,'combined68_'+arm,level.POLICY if arm!='stall' else pair.h.rank.POLICY,
                      pair.w.payload_hash((level.PLAN,stall.PLAN,arm)),arm)


def run_one(context, arm, ticks):
    prepared,_,late,previous,rows,hashes,seal = context
    return pair.replay(prepared,late,'joint',ticks,previous['joint',ticks][0],rows[arm],hashes[arm],
                       seal,trial=trial(arm))


def attribute(before, after, market, ticks):
    """Both new and withdrawn requests are possible. Unfilled requests remain in the denominator."""
    a,old = before
    b,new = after
    first,second = grid.snapshot(a),grid.snapshot(b)
    check(old.keys()<=first[0].keys() and new.keys()<=second[0].keys(),'FILL_KEYS')
    rows = []
    for key in sorted(first[0].keys()|second[0].keys(),key=lambda k:k[2]):
        x,y = old.get(key),new.get(key)
        def state(path,snapshot):
            if path:
                return 'FILLED'
            if key not in snapshot[0]:
                return 'NO_REQUEST'
            return grid.no_attempt_reason(key,snapshot,market,ticks,ticks)[0]
        impact = legs.frag.difference(legs.frag.economics(x),legs.frag.economics(y))
        if key not in first[0]:
            kind = 'ADDED'
        elif key not in second[0]:
            kind = 'REMOVED'
        else:
            kind = pair.contribution(x,y,False)
        rows.append(dict(key=key,kind=kind,before=state(x,first),after=state(y,second),
                         original=x.shape if x else None,changed=y.shape if y else None,**impact))
    totals = {name:sum((r[name] for r in rows),D(0)) for name in ('net','cash','settlement_mark')}
    check(totals['net']==D(b['settled_net'])-D(a['settled_net']) and
          totals['cash']==D(b['daily'][-1]['cash'])-D(a['daily'][-1]['cash']),'CASH')
    direct = sum((r['net'] for r in rows if r['kind'] in ('ADDED','REMOVED')),D(0))
    def group(links):
        return dict(count=len(links),net=sum((r['net'] for r in links),D(0)))
    return dict(**totals,direct=direct,other=totals['net']-direct,groups=pair.original.split(rows,'kind',group),
                p7=grid.gate_changes(first,second),rows=rows)


def effects(baseline,level_only,stall_only,both):
    diff = j.split(baseline,level_only,stall_only,both)
    return dict(level=diff['fee_only'],stall=diff['tick_only'],interaction=diff['interaction'],
                change=diff['change'])


def focused(rows, books, market, ticks):
    # Keep the previously identified 7 rounds separate. Read only after all signals are sealed.
    from scripts.research import subing_original_support67 as support
    earlier = pair.read(support.OUTPUT,support.FIRST)['paired']
    result = []
    for record in earlier:
        if not record['legs'] or record['restriction']!='GEOMETRY_ONLY':
            continue
        at = j.AT(record['at'])
        key = ('JM2605','LONG',at)
        variants = {}
        for arm,(book,rounds) in books.items():
            decision = rows[arm][at]
            check((decision['contract'],decision['side'])==key[:2],'FOCUS')
            path = rounds.get(key)
            status = decision['action']
            if status.startswith('OPEN_'):
                status = 'FILLED' if path else grid.no_attempt_reason(key,grid.snapshot(book),market,ticks,ticks)[0]
            variants[arm] = dict(geometry=decision['geometry'],action=decision['action'],result=status,
                                 legs=path.legs if path else None)
        result.append(dict(at=at,variants=variants))
    check(len(result)==7,'FOCUS_COUNT')
    return dict(source=support.FIRST,rows=result)


def compare(context, ids, ticks):
    prepared,market,_,controls,rows,hashes,proof = context
    parent,reference = controls['joint',ticks]
    stats,books = {},{}
    baseline = pair.protocol()['results'][str(ticks)]['accounts']['joint']
    for arm in ARMS:
        digest = parent if arm=='base' else ids[arm,ticks]
        report = reference if arm=='base' else pair.read(OUTPUT/'accounts',digest)
        if arm!='base':
            check((report['protocol'],report['arm'],report['proof'],report['parent'],report['slippage_ticks'],
                   D(report['fee_factor']))==(PLAN,trial(arm).label+'_joint',proof,parent,ticks,1),'ACCOUNT')
        expected = wire(list(rows[arm].values()))
        j.verify_report(report,dict(reference,scale=hashes[arm]),expected,market)
        rounds = grid.audit_rounds(report,market,D(1),ticks)
        j.boundary.boundary_check(report,market,rounds)
        p6 = legs.check_plans(report,market,(ticks,ticks))
        risk = legs.frag.recognize_risk(report,rounds)
        metrics = j.timing.metrics(report,prepared[0],market)
        if arm=='base':
            check(baseline==dict(account=digest,**wire(metrics)),'CONTROL_METRICS')
        profits = [D(r['net']) for r in report['closed']]
        stats[arm] = dict(account=digest,run=report['run_id'],**metrics,filled=len(rounds),
                          attempts=len(report['attempts']),p6=p6,halts=len(risk['halts']),
                          closed_without_best=sum(profits)-max(profits) if profits else None)
        books[arm] = report,rounds
    changes = {}
    for x,y in [('base','level'),('base','stall'),('base','both'),('level','both'),('stall','both')]:
        detail = attribute(books[x],books[y],market,ticks)
        quarters = pair.quarter_deltas(stats[x]['quarters'],stats[y]['quarters'])
        check(detail['net']==sum(quarters['deltas']),'QUARTERS')
        changes[x+'_'+y] = dict(**detail,quarters=quarters)
    contrasts = {field:effects(*(stats[k][field] for k in ARMS)) for field in ('net','realized','floating','fees')}
    return dict(accounts=stats,changes=changes,effects=contrasts,earlier=focused(rows,books,market,ticks))


def study(ids=None):
    context = setup()
    rows,hashes,seal = context[-3:]
    check(pair.read(OUTPUT,seal)==dict(protocol=PLAN,source=pair.PARENT,level=MARKET,stall=BOX,scales=hashes,
          rows=wire({k:list(v.values()) for k,v in rows.items()})),'PROOF')
    if ids is None:
        ids = {}
        for arm in ARMS[1:]:
            for ticks in pair.COSTS:
                ids[arm,ticks] = run_one(context,arm,ticks)
                print(arm,ticks,ids[arm,ticks],flush=True)
    check(set(ids)=={(a,k) for a in ARMS[1:] for k in pair.COSTS} and len(set(ids.values()))==6,'MATRIX')
    results = {str(k):compare(context,ids,k) for k in pair.COSTS}
    check(len({r['run'] for v in results.values() for r in v['accounts'].values()})==8,'IDENTITY')
    return pair.store(OUTPUT,dict(protocol=PLAN,proof=seal,source=pair.PARENT,results=results,original_score=None))


EXTRA = 'd590bcf0e3c60448b59b1b4106568c1089e2680d50b03036524363afc029f519'
FIRST = 'ea411fea4e4bbf402e67189ae948eed29cd4209ae37d10a4b4034f4fa04ebd3f'
DELAY = 'b36c3bb424c33a43ec960ed9b4ee9bcb454ab17e6829fe3edebc5d78156acceb'
SCENARIOS = ('first1','first2','delayed1','delayed2')


def extension():
    raw = (level.ROOT/'docs/research/subing-adaptive-combined68.md').read_bytes()
    check(sha256(raw.split('\\n## 追加结果\\n'.encode(),1)[0]).hexdigest()==EXTRA,'EXTRA')
    context = setup()
    main,delay = pair.read(OUTPUT,FIRST),pair.read(timing.OUTPUT,DELAY)
    check((main['protocol'],main['proof'],delay['protocol'],delay['source'])==
          (PLAN,context[-1],timing.PLAN,timing.SOURCE),'PROVENANCE')
    return context,main,delay


def stress_run(context, scenario, parent):
    check(scenario in SCENARIOS[1:],'SCENARIO')
    prepared,_,late,_,rows,scales,seal = context
    ticks = int(scenario[-1])
    run = pair.h.Replay(prepared,'rank59','base',late)
    check(run.scale_hash==scales['stall'],'PARENT_SCALE')
    run.rows = dict(rows['stall'])
    run.signal_hash = pair.w.payload_hash(list(run.rows.values()))
    run.profile = 'stall68_'+scenario+'_exit1'
    run.arm = 'stall68_timing'
    run.policy = ':'.join((run.policy,EXTRA,run.profile,seal,parent))
    old = run.book
    policy = legs.Policy(**dict(asdict(old.policy),slippage_ticks=ticks,exit_ticks=1))
    ident = pair.w.payload_hash((old.run_id,run.policy,run.signal_hash))
    delayed = scenario.startswith('delayed')
    factory = timing.Account if delayed else legs.Account
    run.book = factory(ident,policy,calendar=old.calendar)
    run.drive()
    report = (timing.report(run,ticks,parent) if delayed else legs.record(run,prepared[0],(ticks,1),parent))
    report.update(protocol=EXTRA,source=FIRST,timing=DELAY,scenario=scenario,proof=seal)
    return pair.store(OUTPUT/'accounts',report).stem


def verify_extra(candidate,scenario,source,seal,scale):
    check(scenario in SCENARIOS[1:] and
          (candidate['protocol'],candidate['source'],candidate['timing'],candidate['scenario'],candidate['proof'],
           candidate['parent'],candidate['entry_ticks'],candidate['exit_ticks'],D(candidate['fee_factor']),
           candidate['scale'],candidate['arm'])==
          (EXTRA,FIRST,DELAY,scenario,seal,source,int(scenario[-1]),1,1,scale,'stall68_timing'),'CLOCK_ARM')


def stress_audit(context, main, delay, ids):
    prepared,market,_,controls,rows,scales,seal = context
    check(set(ids)==set(SCENARIOS[1:]) and len(set(ids.values()))==3,'TIME_MATRIX')
    baseline = main['results']['1']['accounts']
    first = baseline['stall']['account']
    results,identities = {},set()
    excluded = {k for k,v in rows['stall'].items() if v['action']==WAIT}
    check(len(excluded)==33,'EXCLUSIONS')
    for name in SCENARIOS:
        ticks = int(name[-1])
        delayed = name.startswith('delayed')
        source = delay['accounts'][name[:-1]][name[-1]]
        if name=='first1':
            digest = first
            check(controls['joint',1][0]==baseline['base']['account']==source,'FIRST_CONTROL')
            parent = controls['joint',1][1]
        else:
            digest = ids[name]
            parent = pair.read((timing.OUTPUT if delayed else legs.OUTPUT)/'accounts',source)
        candidate = pair.read(OUTPUT/'accounts',digest)
        if name=='first1':
            check(candidate['parent']==source and candidate['proof']==seal and candidate['protocol']==PLAN and
                  candidate['arm']==trial('stall').label+'_joint' and candidate['slippage_ticks']==1 and
                  D(candidate['fee_factor'])==1,'FIRST_EXISTING')
        else:
            verify_extra(candidate,name,source,seal,scales['stall'])
        states,books = [],[]
        for arm,report in (('base',parent),('stall',candidate)):
            identities.add(report['run_id'])
            reference = dict(controls['joint',1][1],costs=report['costs'])
            j.verify_report(report,reference,wire(list(rows[arm].values())),market)
            rounds = legs.audit_rounds(report,market,(ticks,1))
            if delayed:
                j.timing.delay_proof(report,market,ticks)
            else:
                j.boundary.boundary_check(report,market,rounds)
            legs.check_plans(report,market,(ticks,1))
            stats = j.timing.metrics(report,prepared[0],market)
            stats['p7_halts'] = len(legs.frag.recognize_risk(report,rounds)['halts'])
            if arm=='base':
                check(wire(stats)==delay['stats'][name],'REFERENCE_STATS')
            states.append(stats)
            books.append((report,rounds))
        delta = attribute(*books,market,ticks)
        quarters = pair.quarter_deltas(*(x['quarters'] for x in states))
        check({x['key'][2] for x in delta['rows'] if x['kind']=='REMOVED'}==excluded and
              'ADDED' not in delta['groups'] and sum(quarters['deltas'])==delta['net'],'SAME_REMOVED')
        if name=='first1':
            check(wire(dict(**delta,quarters=quarters))==main['results']['1']['changes']['base_stall'],
                  'FIRST_COMPARISON')
        results[name] = dict(parent=source,account=digest,before=states[0],after=states[1],
                             impact=delta,quarters=quarters)
    check(len(identities)==8,'UNIQUE_RUNS')
    return pair.store(OUTPUT,dict(protocol=EXTRA,source=FIRST,timing=DELAY,proof=seal,
                                  results=results,independent_score=None))


def stress(ids=None):
    context,main,delay = extension()
    if ids is None:
        ids = {}
        for name in SCENARIOS[1:]:
            ids[name] = stress_run(context,name,delay['accounts'][name[:-1]][name[-1]])
            print(name,ids[name],flush=True)
    return stress_audit(context,main,delay,ids)


if __name__=='__main__':
    print(study())
    print(stress())
