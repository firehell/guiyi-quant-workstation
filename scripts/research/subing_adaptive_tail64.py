"""Ex-post sensitivity of quote retry only, explicitly ineligible as a trading policy."""
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_second64 as s

PLAN = 'bb70726649161dc0b3e3400f668e19c2c0972297c9d0bfcd55bf1bbee6a2e8d2'
SOURCE = '73338852018204df12a2a76abc3776cdaaf5b5e44f84aa058ab335a8d60916f0'
OUTPUT = s.OUTPUT.parent/'tail'
read,store = s.friction.holding.read,s.base.entry.store


def require(ok,why):
    if not ok:
        raise ValueError('TAIL64_'+why)


def winners(rows):
    eligible = [r for r in rows if r['mechanism']==s.DIRECT and r['after']['closed'] and D(r['delta'])>0]
    return sorted(eligible,key=lambda r:(-D(r['delta']),tuple(r['anchor'])))[:2]


def subjects(rows):
    return frozenset((x['anchor'][0],x['anchor'][1],s.AT(x['grant']['known_at'])) for x in rows)


def replay(prepared, late, reference, waits, removed):
    keys = subjects(removed)

    class Suppress(s.Account):
        def _grant_if_only_quote_blocks(self,row,request):
            ordinary = super()._grant_if_only_quote_blocks(row,request)
            if ordinary and (request.contract,request.side,request.confirmed_at) in keys:
                return None
            return ordinary

    run = s.history.Replay(prepared,'rank59','base',late)
    book = run.book
    run.rows = s.joint.filt.filtered(run.rows,waits)
    run.signal_hash = s.w.payload_hash(list(run.rows.values()))
    require(s.c.short._wire(list(run.rows.values()))==reference['signal_decisions'] and
            run.signal_hash==reference['signals'] and run.scale_hash==reference['scale'] and not book.tape,'CONTROL')
    run.profile = s.friction.key(D(1),2)
    run.arm = 'ex_post_omitted_grants'
    run.policy = ':'.join((reference['version'],PLAN,run.arm))
    identity = s.w.payload_hash((reference['run_id'],run.policy,SOURCE,sorted(keys)))
    run.book = Suppress(identity,replace(book.policy,slippage_ticks=2),calendar=book.calendar)
    result = s.c.audited_report(run.drive())
    result.update(protocol=PLAN,source=SOURCE,fee_factor=D(1),slippage_ticks=2,
                  removed=sorted(keys),grace=s.grace.grant_report(run))
    return store(OUTPUT/'accounts',result).stem


def setup():
    raw = (s.friction.ROOT/'docs/research/subing-adaptive-tail64.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    refs,examples = s.protocol()
    parent = read(s.OUTPUT,SOURCE)
    r = parent['results']['2']
    require(parent['protocol']==s.PLAN and parent['source']==s.SOURCE and r['parent']==refs[2][0],'PARENT')
    full = read(s.OUTPUT/'accounts',r['account'])
    require(full['protocol']==s.PLAN and full['slippage_ticks']==2 and D(full['fee_factor'])==1,'TICKS')
    selected = winners(r['all_signals'])
    require(len(subjects(selected))==2,'TWO_WINNERS')
    prepared = s.history.prepare(market_only=True)
    originals,late,_,narrow = s.joint.protocol()
    baseline = s.joint.geometry(originals[1][1])
    waits,_,_ = s.joint.prove_filter(prepared,baseline,narrow)
    return prepared,late,full,waits,selected,refs[2][1],r,examples


def run_accounts(context):
    prepared,late,full,waits,selected,*_ = context
    ids = []
    for n in (1,2):
        digest = replay(prepared,late,full,waits,selected[:n])
        print(n,digest,flush=True)
        ids.append(digest)
    return ids


def prefix(full,report,cut):
    def before(book,series,key):
        def normalize(k,v):
            if k in ('request_id','decision_id','fill_id') and isinstance(v,str):
                return v.removeprefix(book['run_id']+':')
            return v
        return [{k:normalize(k,v) for k,v in row.items()}
                for row in book[series] if s.AT(row[key])<cut]
    counts = {}
    for series in ('daily','fills','attempts','order_events','management'):
        key = 'fill_at' if series=='fills' else 'at'
        prior = before(full,series,key)
        require(prior==before(report,series,key),'PREFIX_'+series)
        counts[series] = len(prior)
    return counts


def concentration(parent):
    by_contract = defaultdict(D)
    for x in parent['all_signals']:
        by_contract[x['anchor'][0]]+=D(x['delta'])
    by_quarter = {x['end']:D(x['delta']) for x in parent['quarters']}
    total = D(parent['net_delta'])
    require(sum(by_quarter.values())==sum(by_contract.values())==total,'TOTAL')
    def split(groups):
        return dict(deltas=groups,positive=sum(v>0 for v in groups.values()),
                    without_largest=total-max(groups.values()))
    return dict(contracts=split(by_contract),quarters=split(by_quarter))


def audit(context,ids):
    prepared,_,full,_,selected,old,parent,examples = context
    ex = prepared[0]
    market,risk_market = s.retry.Market(ex),s.streak.Market(ex)
    clocks = s.joint.read_clock(s.joint.geometry(old),market)
    first = s.friction.audit_rounds(old,market,D(1),2)
    results = []
    for n,digest in zip((1,2),ids,strict=True):
        removed = selected[:n]
        report = read(OUTPUT/'accounts',digest)
        s.joint.verify_report(report,old,old['signal_decisions'],market)
        require((report['protocol'],report['source'],report['slippage_ticks'],D(report['fee_factor']))==
                (PLAN,SOURCE,2,1) and report['removed']==s.c.short._wire(sorted(subjects(removed))),'IDENTITY')
        paths = s.friction.audit_rounds(report,market,D(1),2)
        risk = s.fragility.recognize_risk(report,paths)
        legs = defaultdict(list)
        for leg in report['fills']:
            legs[s.AT(leg['fill_at'])].append(leg)
        focus = {s.AT(g[k]['at']) for g in report['grace'] for k in ('initial','retry') if k in g}
        snapshots,_,_ = s.streak.funding(report,risk_market,legs,focus)
        grants = s.grant_proof(report,market,2,clocks,snapshots,risk)
        comp = s.attribution(old,report,first,paths,market,2,grants,examples)
        after = {(x['anchor'][0],x['anchor'][1],x['anchor'][2].isoformat()):x for x in comp['all_signals']}
        blocked = {tuple(row['anchor']) for row in removed}
        require(not grants.keys() & blocked and len(after)==len(parent['all_signals']),'GRANTS')
        cut = min(s.AT(x['before']['at']) for x in removed)
        counts = prefix(full,report,cut)
        attempts,events,_ = s.retry.attempts(report)
        changed = []
        for prev in parent['all_signals']:
            k = tuple(prev['anchor'])
            pair = after[k]
            now = pair['after']
            if k in blocked:
                expected = s.AT(prev['before']['at'])
                attempt = attempts[k]
                if expected==cut or attempt['status']=='QUEUED':
                    require(now['status']==s.grace.QUOTE_REJECTED and now['at']==expected and
                            [e['status'] for e in events[attempt['request_id']]]==['PENDING','REJECTED'],
                            'CANCELLED_QUOTE')
            delta = pair['delta']-D(prev['delta'])
            if delta or s.c.short._wire(now)!=prev['after'] or k in blocked:
                changed.append(dict(anchor=k,removed=k in blocked,delta=delta,before=prev['after'],after=now))
        static = D(parent['net_delta'])-sum(D(x['delta']) for x in removed)
        other = sum((x['delta'] for x in changed if not x['removed']),D(0))
        require(sum(x['delta'] for x in changed)==comp['net_delta']-D(parent['net_delta']),'CLOSURE')
        results.append(dict(account=digest,cut=cut,prefix=counts,grants=len(grants),changed=changed,
                            results=s.timing.metrics(report,ex,market),fixed=comp['fixed'],static=static,
                            actual=comp['net_delta'],indirect=other,p7=comp['p7'],
                            nonstatic=comp['net_delta']-static,mechanisms=comp['mechanisms']))
    return store(OUTPUT,dict(protocol=PLAN,source=SOURCE,winners=selected,
                             concentration=concentration(parent),results=results))


def study(ids=None):
    context = setup()
    return audit(context,run_accounts(context) if ids is None else ids)


if __name__=='__main__':
    print(study())
