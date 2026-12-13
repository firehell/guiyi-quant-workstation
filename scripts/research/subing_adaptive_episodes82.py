"""Single-opportunity replay. Independent initial states, never a combined P&L."""
from collections import Counter
from copy import copy
from decimal import Decimal as D
from hashlib import sha256
from itertools import groupby

from scripts.research import subing_original_chain71 as chain

read,store,wire,digest,AT = chain.read,chain.store,chain.wire,chain.digest,chain.timing.AT
PLAN = 'f6a2a082c89bb05262a618d5df109faa1828fda673aae71ee88bdc4da016bcca'
VERSION = 'jm15_single_cross_flat_origin_71_v1'
OUTPUT = chain.ROOT/'output/subing-adaptive-82/episodes'
BASE = '65f3d1b0018b6bb4cd1d9ff0bdc3d63f15f9f9024370ef28977658802bbf51cc'
TICKS = (1,2)
# Display times only. No answers, position sizes or historical order outcomes.
QUESTIONS = tuple(AT(x+':00+00:00') for x in (
    '2025-12-11T05:45','2025-12-17T03:00','2025-12-17T06:45','2026-01-09T02:45',
    '2026-01-12T06:30','2026-01-13T03:15','2026-01-26T06:30','2026-01-30T13:30',
    '2026-02-10T02:00','2026-02-12T02:00','2026-02-13T01:45','2026-03-02T03:30',
    '2026-03-10T06:45','2026-03-17T01:45'))
MARCH = AT('2026-03-02T03:30:00+00:00')


def require(ok,reason):
    if not ok:
        raise ValueError('EPISODES82_'+reason)


def protocol():
    a,b,_ = (chain.ROOT/'docs/research/subing-adaptive-episodes82.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    require(b and sha256(a).hexdigest()==PLAN,'PLAN')
    chain.check_plan()


def prepare(q):
    protocol()
    raw = chain.signals(q,chain.PROBE)
    require(raw[2]==BASE and len(raw[0])==1379 and all(raw[0][at]['contract']=='JM2605' for at in QUESTIONS),
            'TAPE')
    return raw


class Factory:
    def __init__(self,q,raw,ticks):
        require(ticks in TICKS and raw[2]==BASE,'ARM')
        self.template = chain.Chain(q,chain.PROBE,ticks,raw)
        self.ticks = ticks
        self.start,self.day = {},{}
        for i,minute in enumerate(self.template.minutes):
            bar = minute.execution.bar
            self.start.setdefault(bar.trading_day,i)
            if minute.active_rank1:
                self.day[bar.bar_end] = bar.trading_day
        self.subjects = sorted(set(QUESTIONS)|{t for t,r in raw[0].items() if r['action'].startswith('OPEN_')})
        require(len(self.subjects)==346 and set(self.subjects)<=self.day.keys(),'ANCHORS')

    def fresh(self,at):
        # The immutable market archives are shared. Each mutable account and manager starts new.
        src = self.template
        require(at in self.subjects and not src.book.tape and not src.book.positions,'INITIAL_STATE')
        r = copy(src)
        r.policy = ':'.join((VERSION,PLAN,src.policy))
        r.rows = {at:src.rows[at]}
        r.signal_hash = digest(list(r.rows.values()))
        uid = digest((r.policy,src.book.run_id,r.signal_hash,self.day[at],self.ticks))
        r.book = type(src.book)(uid,src.book.policy,calendar=src.book.calendar)
        # Calendar tables are read-only. The manager uses value replacement for frozen DecisionState.
        r.managers = {k:copy(v) for k,v in src.managers.items()}
        require(all(x.state.as_of is None and not x.state.quantity and x.opening_fill is None
                    and not x.allow_reviewed_b16 for x in r.managers.values()),'MANAGER')
        r.daily,r.attempts,r.managed,r.switches,r.withheld = [],[],[],[],[]
        return r

    def run(self,at):
        run = self.fresh(at)
        first = self.start[self.day[at]]
        clock = lambda row:row.execution.bar.bar_end
        stop = first
        feed = (run.minutes[i] for i in range(first,len(run.minutes)))
        for when,group in groupby(feed,key=clock):
            batch = tuple(group)
            stop += len(batch)
            run.advance(batch)
            b = run.book
            if (when>=at and run.daily and run.daily[-1]['at']==when and not b.positions
                    and not b.pending_opens and not b.pending_exits):
                break
        run.minutes = run.minutes[first:stop]
        require(run.daily and run.daily[0]['day']==self.day[at] and
                run.daily[-1]['at']==clock(run.minutes[-1])>=at and
                len(run.attempts)==int(run.rows[at]['action'].startswith('OPEN_')),'END')
        report = chain.h.c.audited_report(run)
        report.update(window='JM15_SINGLE_FROM_DAY_OPEN',protocol=PLAN,proof=BASE,episode_at=at,
                      management_policy=chain.management.POLICY,fee_factor=D(1),slippage_ticks=self.ticks)
        return store(OUTPUT/'accounts',report).stem


FOCUS = {1:'c68b4aa2b32785c07461deae9ca4d9fbb77ebc8f82083f137b728de4c7b3be83',
         2:'ccf61ce945b3a710d0ba6616b0270b9de3a3aa544792c206d63353cf400e2c54'}


def episode(ticks,at=MARCH):
    pin = index(ticks)[at]
    report = read(OUTPUT/'accounts',pin)
    require((report['protocol'],report['proof'],AT(report['episode_at']),report['slippage_ticks'])==
            (PLAN,BASE,at,ticks) and len(report['signal_decisions'])==1,'INDEX')
    return report


def build(q,raw,ticks):
    engine = Factory(q,raw,ticks)
    refs = {}
    for at in engine.subjects:
        refs[at.isoformat()] = engine.run(at)
        if len(refs)%50==0:
            print(ticks,len(refs),flush=True)
    require(refs[MARCH.isoformat()]==FOCUS[ticks] and len(set(refs.values()))==346,'EPISODES')
    return store(OUTPUT/'index',dict(protocol=PLAN,base=BASE,ticks=ticks,episodes=refs)).stem


PINS = {1:'c954d7d41034ac8da84587316318ccb0144607a31d75c7753370677a65b5912c',
        2:'46d34b70deb37dc5893424a9969a2456bb07edf6043d4d2796a81abc20edb637'}
ADMISSION = 'ed341c71b643925511919a94015236fb7de54837dd4dfcecac58f27f4bd73d01'


def index(ticks):
    row = read(OUTPUT/'index',PINS[ticks])
    refs = row['episodes']
    require((row['protocol'],row['base'],row['ticks'])==(PLAN,BASE,ticks) and
            refs[MARCH.isoformat()]==FOCUS[ticks] and len(refs)==len(set(refs.values()))==346,'INDEX_PIN')
    return {AT(k):v for k,v in refs.items()}


def compare(signal,isolated,book,ticks):
    require(isolated['signal_decisions']==[signal] and isolated['episode_at']==signal['at'] and
            isolated['protocol']==PLAN and isolated['proof']==BASE and isolated['slippage_ticks']==ticks and
            isolated['run_id']!=book['run_id'] and all(isolated[k]==book[k] for k in
               ('arm','terms','factors','mode','costs','management_policy','fee_factor','scale','slippage_ticks')),
            'SAME_SIGNAL')


def trace(report,item,prices=True):
    start = item.legs[0]['fill_at']
    end = item.legs[-1]['fill_at'] if item.path.closed else None
    marks = [r for r in report['management'] if r['contract']==item.path.contract and
             start<=r['at'] and (end is None or r['at']<end)]
    omit = {'decision_id','fill_id'}
    if not prices:
        omit.update(('price','gross','fee'))
    return dict(fills=[{k:v for k,v in leg.items() if k not in omit} for leg in item.legs],management=marks)


def covered(row):
    return row['closed'] and not row['first_gap']


def summarize(row):
    gap = row['first_gap']
    return dict(complete=covered(row),closed=row['closed'],first_gap=gap['category'] if gap else None,
                first_gap_at=gap['at'] if gap else None,classification=row['classification'],
                full=bool(covered(row) and row['normal_holds'] and row['reductions']),
                transferred=bool(row['handovers']),remaining=row['ending_lots'],steps=row['steps'])


def original_paths(q,book,t):
    from scripts.research import subing_original_obligations76 as ob
    source, = [r for r in read(ob.receipts.OUTPUT,ob.SOURCE72)['results'] if r['ticks']==t]
    bridge = read(chain.OUTPUT,ob.BRIDGE71)['bridges'][f'old{t}_new{t}']
    narrow = read(chain.ROOT/'output/subing-adaptive-73/restart/narrow',ob.NARROW73[t])
    results = ob.audit(q,book,source,bridge,narrow,t)['rounds']
    return {(c,s,AT(at)):summarize(r) for r in results for c,s,at in [r['anchor']]}


def audit_position(q,market,proof,report,item,t,days):
    from types import SimpleNamespace
    from scripts.research import subing_original_obligations76 as ob
    ledger = ob.replay.Ledger(report)
    path, = ledger.rounds.values()
    require(path.position==item.path.position,'LEDGER')
    orders = ob.legs.obligation(ledger,report)
    ob.audit_receipts(path,orders,ledger,market.rows,report)
    # Reuse the single-position receipt checks on the exact minute span of this account.
    minutes = tuple(m for row in report['daily'] for m in days[row['day']])
    require(len(minutes)==report['minute_count'],'DAYS')
    scope = SimpleNamespace(sources=q[0].sources,calendar=q[0].calendar,minutes=minutes)
    positions = ob.receipts.audit((scope,q[1],None),report,t)['positions']
    roots = ob.root_map(wire(dict(positions=positions)))
    row = ob.read_round(path,report['management'],ledger,list(orders.values()),proof,roots)
    return summarize(row)


def analyze(q,raw,t,market,proof,days,labels):
    from scripts.research import subing_original_admission82 as a
    book = read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,t])
    require(chain.verify(chain.PROBE,t,book)['proof']==BASE,'BOOK')
    old = chain.grid.audit_rounds(book,market,D(1),t)
    chain.check_clocks(book,market,old)
    past = original_paths(q,book,t)
    require(past.keys()==old.keys(),'PATHS')
    refs = index(t)
    expected = {at for at,r in raw[0].items() if r['action'].startswith('OPEN_')}
    require(len(expected)==341 and set(refs)==expected|set(QUESTIONS),'SCOPE')
    rows,seen = {},set()
    for at,pin in sorted(refs.items()):
        report = read(OUTPUT/'accounts',pin)
        signal = wire(raw[0][at])
        compare(signal,report,book,t)
        key = a.identity(signal)
        detail = labels[key]
        require(detail['rank59']['action']==signal['action'] and detail['source']==signal['source'] and
                report['daily'][0]['day']==detail['trading_day'] and report['run_id'] not in seen,'SOURCE')
        seen.add(report['run_id'])
        paths = chain.grid.audit_rounds(report,market,D(1),t)
        chain.check_clocks(report,market,paths)
        if at not in expected:
            require(not paths and not report['attempts'] and not report['management'] and
                    not detail['execution'][str(t)],'CONTROL')
            continue
        attempt = chain.grid.snapshot(report)
        require(set(attempt[0])=={key} and set(paths)<={key},'ONE')
        state = detail['execution'][str(t)]['status']
        require((state=='FILLED')==(key in old),'OPEN')
        info,shape = None,None
        if key in paths:
            status = 'FILLED'
            item = paths[key]
            info = audit_position(q,market,proof,report,item,t,days)
            shape = digest(trace(report,item,False))
            if key in old:
                require(trace(book,old[key])==trace(report,item) and info==past[key],'CHANGED_PATH_'+str(key))
        else:
            status = chain.grid.no_attempt_reason(key,attempt,market,t,t)[0].removeprefix('CANCELLED:')
            require(not report['management'] and key not in old,'FLAT')
        require(state in (a.OCCUPIED,a.P7) or status==state,'UNEXPLAINED')
        support = detail['support']
        rows[key] = dict(account=pin,continuous=state,isolated=status,path=info,shape=shape,
                         support=support['has_near_support'],grade=support['grade'],
                         robust=bool(support['has_near_support'] and support['survives_one_removal']
                                     and support['across_month']))
    return rows


def study(rebuild=False):
    from collections import defaultdict
    from scripts.research import subing_original_admission82 as a, subing_original_obligations76 as ob
    q = chain.h.prepare(market_only=True)
    raw = prepare(q)
    if rebuild:
        for t in TICKS:
            require(build(q,raw,t)==PINS[t],'REBUILD')
    strict = chain.verify(chain.STRICT,1,read(chain.OUTPUT/'accounts',chain.PINS[chain.STRICT,1]))
    market = chain.grid.retry.Market(q[0])
    proof = ob.replay.Market(q[0],q[1])
    days = defaultdict(list)
    for minute in q[0].minutes:
        days[str(minute.execution.bar.trading_day)].append(minute)
    labels = a.lookup(read(a.OUTPUT,ADMISSION))
    pair = [analyze(q,raw,t,market,proof,days,labels) for t in TICKS]
    return combine(strict,*pair,market)


def counts(rows):
    matched = [r for r in rows if r['grade']=='DIRECT_MATCH']
    return dict(n=len(rows),grades=Counter(r['grade'] for r in rows),
                near=sum(r['support'] for r in rows),robust=sum(r['robust'] for r in rows),direct=len(matched))


def stages(groups,field):
    common = set.intersection(*[set(k for k,r in group.items() if r[field]=='FILLED') for group in groups])
    res = {}
    for stage in ('opened','complete','full','transfer'):
        if stage!='opened':
            flag = 'transferred' if stage=='transfer' else stage
            common = {k for k in common if all(group[k]['path'][flag] for group in groups)}
        res[stage] = counts([groups[0][k] for k in common])
        if len(groups)==2:
            same = [k for k in sorted(common) if groups[0][k]['shape']==groups[1][k]['shape']]
            res[stage]['same'] = counts([groups[0][k] for k in same])
            res[stage]['same_keys'] = same
    return res


def first_changes(market,one,two):
    from scripts.research import subing_adaptive_exits71 as exits
    out = []
    for key in sorted(one,key=lambda x:x[2]):
        if not (one[key]['path'] and two[key]['path']):
            continue
        a,b = [exits.group_book(read(OUTPUT/'accounts',r[key]['account']),market,(D(1),t,t))
               for r,t in ((one,1),(two,2))]
        evidence = exits.common_trace(a,b,a['rounds'][key],b['rounds'][key],market)
        same = one[key]['shape']==two[key]['shape']
        require(not same or evidence['first_schedule'] is None,'TIME_OR_SIZE')
        out.append(dict(anchor=key,continuous=all(r[key]['continuous']=='FILLED' for r in (one,two)),
                        same=same,group=evidence['group'],first_manager=evidence['first_manager'],
                        obligation=evidence['first_operative_obligation'],schedule=evidence['first_schedule'],
                        delay=next(iter(evidence['quote_delays']),None)))
    return out


def combine(strict,one,two,market):
    require(one.keys()==two.keys() and len(one)==341 and
            all(one[k][f]==two[k][f] for k in one for f in ('grade','support','robust')),'PAIR')
    summary = {}
    for name,groups in (('1',[one]),('2',[two]),('both',[one,two])):
        row = {f:stages(groups,f) for f in ('continuous','isolated')}
        if len(groups)==1:
            row['flow'] = Counter(x['continuous']+' -> '+x['isolated'] for x in groups[0].values())
            row['gaps'] = Counter(x['path']['first_gap'] for x in groups[0].values()
                                  if x['path'] and x['path']['first_gap'])
        summary[name] = row
    evidence = [dict(anchor=k,one=one[k],two=two[k]) for k in sorted(one,key=lambda k:k[-1])]
    changes = first_changes(market,one,two)
    return store(OUTPUT,dict(protocol=PLAN,index={str(t):PINS[t] for t in TICKS},strict=strict,changes=changes,
                       admission=ADMISSION,summary=summary,rows=evidence,independent_score=None))


if __name__=='__main__':
    print(study(rebuild=True))
