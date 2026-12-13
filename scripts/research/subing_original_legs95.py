"""Factorial opening/closing execution stress on the two fixed JM development candidates."""
from collections import Counter
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_legs66 as split
from scripts.research import subing_adaptive_verify81 as audit
from scripts.research import subing_original_blocks94 as blocks
from scripts.research import subing_original_concentration94 as prior
from scripts.research import subing_original_replay92 as newer

ref,base,chain = newer.ref,newer.base,newer.chain
OUTPUT = chain.ROOT/'output/subing-adaptive-95/legs'
PLAN = '85f0a2c99339d9cf4178fb256773adbacbe9e264914562993739b6e8cfca8646'
VERSION = 'subing_candidate95_native_split_ticks_v2'
MODELS = {'89':ref,'92':newer}
MIXED = ((2,1),(1,2))


def check(ok,why):
    if not ok:
        raise ValueError('LEGS95_'+why)


def protocol():
    raw = (chain.ROOT/'docs/research/subing-original-legs95.md').read_bytes()
    check(sha256(raw.partition('\n## 结果\n'.encode())[0]).hexdigest()==PLAN,'PLAN')
    ref.protocol()


class Account(split.Account):
    # Reuse only the mixed P6 and exit pricing. Candidates 89/92 use the native
    # first eligible opening, including a next-session fill, without the 61 expiry.
    _fill_open = chain.base.p9.Account._fill_open


class MixedSizing:
    def attempt(self,minute,row,changed):
        source,plan,review = self._preflight(minute,row,changed)
        self._reviewed_attempt(minute,row,changed,source,review)
        record = self.attempts[-1]
        if 'cost_per_lot' in record:
            check(plan is not None and plan.status=='P6_RISK_ESTIMATED'
                  and plan.target_lots==record['planned'],'SIZING')
            # Portfolio44's budget indicator assumes symmetric ticks. Record the
            # actual mixed P6 result even if P7 subsequently blocked submission.
            record['symmetric_budget_diagnostic'] = {k:record.pop(k) for k in ('sizing','cost_per_lot','budget')}
            record.update(sizing=plan.status,cost_per_lot=plan.loss_per_lot)


class Rank(MixedSizing,base.Replay):
    pass


class Rms(MixedSizing,newer.Replay):
    pass


def parent(model,t):
    r = ref.read(model.OUTPUT/'accounts',model.PINS[t])
    check(r['protocol']==model.PLAN and r['mode']==model.VERSION and
          r['slippage_ticks']==t and r['fee_factor']=='1' and not r['withheld'],'PARENT')
    return r


def inputs(q,model):
    return newer.inputs(q) if model is newer else base.signal_inputs(q,chain.PROBE)


def initialize(q,model,bundle,pair):
    check(pair in split.SPLITS and all(type(t) is int for t in pair) and model in MODELS.values(),'SCOPE')
    open_ticks,exit_ticks = pair
    arm = newer.ARM if model is newer else chain.PROBE
    cls = newer.Replay if model is newer else base.Replay
    if pair in MIXED:
        cls = Rms if model is newer else Rank
    run = cls(q,arm,open_ticks,bundle)
    run.mode = model.VERSION
    run.policy = ':'.join((model.VERSION,model.PLAN,newer.quarter.POLICY,ref.prior.VERSION,ref.prior.PLAN,run.policy))
    ref.manager.install(run,candidate=arm)
    newer.quarter.install(run,candidate=arm)
    original = run.book
    frozen = parent(model,open_ticks)
    check(original.run_id==frozen['run_id'] and run.policy==frozen['version'] and
          run.proof==frozen['proof'] and run.signal_hash==frozen['signals'] and
          ref.wire(list(run.rows.values()))==frozen['signal_decisions'] and
          not original.tape and run.lane=='timed','INPUTS')
    policy = split.Policy(**asdict(original.policy),exit_ticks=exit_ticks)
    run.profile = split.name(pair)
    run.mode = VERSION
    run.policy += ':'+VERSION+':'+PLAN
    identity = ref.digest((original.run_id,model.PINS[open_ticks],run.policy,pair))
    run.book = Account(identity,policy,calendar=original.calendar)
    return run


def build(q,model,bundle,pair):
    run = initialize(q,model,bundle,pair)
    report = chain.h.c.audited_report(run.drive())
    check(len(run.attempts)==len(run.reviews)==sum(x['action'].startswith('OPEN_') for x in run.rows.values()),
          'REVIEWS')
    report.update(protocol=PLAN,proof=run.proof,management_policy=newer.quarter.POLICY,
                  discipline=base.discipline.PLAN,preflight=run.reviews,fee_factor=D(1),
                  entry_ticks=pair[0],exit_ticks=pair[1],parent=model.PINS[pair[0]],
                  dif_overrides=run.dif_overrides,quarter_reviews=run.quarter_reviews)
    return ref.store(OUTPUT/'accounts',report).stem


def rebuild():
    protocol()
    q = chain.h.prepare(market_only=True)
    result = {}
    for name,model in MODELS.items():
        bundle = inputs(q,model)
        for pair in MIXED:
            pin = build(q,model,bundle,pair)
            print(name,pair,pin,flush=True)
            result[name,pair] = pin
    return result


def validate(q,market,risk_market,model,pair,pin,report):
    opening,closing = pair
    source = parent(model,opening)
    check(all(report[k]==source[k] for k in ('proof','signals','signal_decisions','scale','factors','terms','arm',
              'management_policy','discipline','window','fee_factor','minute_count','withheld')) and
          report['terms']==q[0].sources['snapshot'] and len(report['daily'])==783 and
          [(d['day'],d['settlement'],d['at']) for d in report['daily']]==
          [(d['day'],d['settlement'],d['at']) for d in source['daily']] and
          [(s['at'],s['previous'],s['current']) for s in report['switches']]==
          [(s['at'],s['previous'],s['current']) for s in source['switches']],'BOUND_INPUTS')
    if opening==closing:
        check(pin==model.PINS[opening] and source==report,'ORIGINAL_ACCOUNT')
        restored = audit.restore_native(report,q[0],opening)
    else:
        check((report['protocol'],report['mode'],report['entry_ticks'],report['exit_ticks'],report['parent'])==
              (PLAN,VERSION,opening,closing,model.PINS[opening]) and report['run_id']==
              ref.digest((source['run_id'],report['parent'],source['version']+':'+VERSION+':'+PLAN,pair))
              and report['version']==source['version']+':'+VERSION+':'+PLAN,
              'MIXED_ACCOUNT')
        policy = split.Policy(('jm',),slippage_ticks=opening,exit_ticks=closing)
        native = Account(report['run_id'],policy,calendar=q[0].calendar)
        restored = audit.restore_account(report,q[0],native)
    rounds = split.audit_rounds(report,market,pair)
    risk = split.frag.recognize_risk(report,rounds)
    proof = chain.pause.audit(report,risk_market,coords=pair)
    check(len(risk['halts'])==len(proof['halts']) and len(risk['recoveries'])==len(proof['reviews'])==
          sum(x['verdict']=='P7_REVIEW_RECOVERY_OPPORTUNITY' for x in report['preflight']),'PAUSE')
    plans = split.check_plans(report,market,pair)
    if opening!=closing:
        for row in report['attempts']:
            if 'request_id' in row:
                plan = report['projections']['opening_plans'][row['request_id']][1]
                check(D(row['cost_per_lot'])==D(plan['loss_per_lot']),'PLAN_COST')
    net = D(report['settled_net'])
    return rounds,dict(account=pin,restored=restored,net=net,quarterly=blocks.changes(report['daily'],net),
                       plans=plans,halts=len(risk['halts']),recoveries=len(risk['recoveries']),
                       risk=ref.digest(proof),orders=chain.check_clocks(report,market,rounds),
                       fills=len(report['fills']),fees=D(report['fees']),drawdown=D(report['minute_drawdown']),
                       floating=sum(x.floating for x in rounds.values()),remaining=report['ending_lots'],
                       pending=report['pending_orders'],rounds=len(rounds))


def components(trade,market,ticks):
    """Signed cash relative to observed minute closes. Terminal lots marked, never filled."""
    sign = 1 if trade.path.side=='LONG' else -1
    prices,slip,fees = D(0),D(0),D(0)
    for fill in trade.legs:
        minute = market.rows[fill['contract'],ref.at(fill['fill_at'])]
        fact,bar = minute.execution.facts,minute.execution.bar
        k = 0 if fill['action']=='OPEN' else 1
        weight = fact.multiplier*fill['quantity']
        prices += (-sign if not k else sign)*bar.close*weight
        slip -= fact.tick_size*ticks[k]*weight
        fees -= D(fill['fee'])
    if not trade.path.closed:
        bar = market.end.execution.bar
        left = trade.path.quantity(bar.bar_end)
        check(left>0 and bar.physical_contract==trade.path.contract,'MARK')
        prices += sign*left*market.end.execution.facts.multiplier*market.execution.physical_settlement[
            bar.physical_contract,bar.trading_day]
    check(prices+slip+fees==trade.settled,'ROUND_BRIDGE')
    return dict(mark=prices,slippage=slip,fees=fees)


def first_management_change(a,b,books,market):
    """Compare completed management decisions only up to the first different action."""
    def timeline(book,path):
        events = {}
        for row in book['management']:
            clock = ref.at(row['at'])
            if (row['contract']!=path.contract or clock<=path.entered or
                    (path.closed and clock>=ref.at(path.closed['exit']))):
                continue
            events.setdefault(clock,[]).append(dict(frequency=row['frequency'],status=row['status'],
                reasons=row['reasons'],handover=(row.get('handover') or {}).get('active_frequency')))
        return events
    paths = a.path,b.path
    x,y = (timeline(r,p) for r,p in zip(books,paths,strict=True))
    for stamp in sorted(x.keys()|y.keys()):
        if x.get(stamp)==y.get(stamp):
            continue
        row = market.rows[a.path.contract,stamp]
        close = row.execution.bar.close
        sign = 1 if a.path.side=='LONG' else -1
        def basis(p):
            lots = p.quantity(stamp)
            entry = D(p.opening['price'])
            return dict(lots=lots,price=entry,
                        floating=sign*lots*(close-entry)*row.execution.facts.multiplier)
        return dict(at=stamp,close=close,source=row.execution.bar.source_identity,
                    before=basis(a.path),after=basis(b.path),
                    earlier_policy=x.get(stamp,[]),later_policy=y.get(stamp,[]))
    return None


def contrast(before,after,market,left,right,books):
    changed = Counter()
    matches = []
    total = dict.fromkeys(('mark','slippage','fees'),D(0))
    for key in sorted(before.keys() & after.keys()):
        a,b = before[key],after[key]
        p,q = components(a,market,left),components(b,market,right)
        diff = {k:q[k]-p[k] for k in p}
        check(sum(diff.values())==b.settled-a.settled,'COMMON')
        for k in p:
            total[k] += diff[k]
        check(a.shape[0]==b.shape[0],'ENTRY_TIME_OR_QUANTITY')
        if a.shape==b.shape:
            status = 'UNCHANGED'
            check(diff['mark']==0,'SAME_TIMELINE')
        elif [leg[1:] for leg in a.shape]==[leg[1:] for leg in b.shape]:
            status = 'CLOCK_ONLY'
        else:
            status = 'QUANTITY_OR_ACTION'
        changed[status] += 1
        row = dict(anchor=key,status=status,delta=b.settled-a.settled,**diff,before=a.shape,after=b.shape)
        if status=='QUANTITY_OR_ACTION':
            row['first_difference'] = first_management_change(a,b,books,market)
        matches.append(row)
    common = sum(total.values())
    lost = -sum((before[k].settled for k in sorted(before.keys()-after.keys())),D(0))
    added = sum((after[k].settled for k in sorted(after.keys()-before.keys())),D(0))
    delta = sum(r.settled for r in after.values())-sum(r.settled for r in before.values())
    check(common+lost+added==delta,'FULL_ACCOUNT')
    return dict(delta=delta,common=common,lost=lost,added=added,components=total,counts=changed,
                removed=len(before)-len(matches),new=len(after)-len(matches),matched=matches)


def analyze(pins):
    protocol()
    q = chain.h.prepare(market_only=True)
    market = chain.grid.retry.Market(q[0])
    risk_market = chain.pause.s57.Market(q[0])
    prior_report = prior.study()
    result = {}
    for name,model in MODELS.items():
        paths,metrics,books = {},{},{}
        for pair in split.SPLITS:
            if pair in MIXED:
                pin = pins[name,pair]
                report = ref.read(OUTPUT/'accounts',pin)
            else:
                pin = model.PINS[pair[0]]
                report = parent(model,pair[0])
            paths[pair],metrics[split.name(pair)] = validate(q,market,risk_market,model,pair,pin,report)
            books[pair] = report
        keys = list(map(split.name,split.SPLITS))
        effects = split.effects([metrics[k]['net'] for k in keys])
        quarterly = [split.effects(group) for group in zip(*(metrics[k]['quarterly'] for k in keys),strict=True)]
        check(all(sum(qr[k] for qr in quarterly)==v for k,v in effects.items()),'QUARTERS')
        pairs = {}
        for a,b in ((0,1),(0,2),(1,3),(2,3),(0,3)):
            lft,rgt = split.SPLITS[a],split.SPLITS[b]
            pairs[keys[a]+'-'+keys[b]] = contrast(paths[lft],paths[rgt],market,lft,rgt,(books[lft],books[rgt]))
        previous = prior_report['tick_change'][name]
        both = pairs['1/1-2/2']
        check(both['delta']==effects['combined'] and
              (both['common'],both['added'],both['lost'])==tuple(previous[k][1] for k in
              ('common','right_only','left_only')),'MATCH_94')
        result[name] = dict(accounts=metrics,net=effects,quarterly=quarterly,comparisons=pairs)
    return ref.store(OUTPUT,dict(protocol=PLAN,version=VERSION,results=result))


def controls():
    """Reproduce both equal-tick corners in memory under the original IDs for byte-level comparison."""
    protocol()
    q = chain.h.prepare(market_only=True)
    for name,model in MODELS.items():
        bundle = inputs(q,model)
        for t in (1,2):
            run = initialize(q,model,bundle,(t,t))
            before = parent(model,t)
            run.book = Account(before['run_id'],run.book.policy,calendar=run.book.calendar)
            report = chain.h.c.audited_report(run.drive())
            report.update(preflight=run.reviews,dif_overrides=run.dif_overrides,quarter_reviews=run.quarter_reviews)
            check(all(before[k]==ref.wire(v) for k,v in report.items()
                      if k not in ('protocol','costs','version','mode')),'CONTROL_REPLAY')
            print(name,t,'verified',model.PINS[t],flush=True)


PINS = {
    ('89',(2,1)):'e1a7e192e46a9e75455606831deed96ba77840922a55abc8cbec19bd1daa3afd',
    ('89',(1,2)):'76b9af4a629e06e40c8d548a9b51a2c946fb4231a27611937240036bda5f0522',
    ('92',(2,1)):'639c85604e0b0228aa144d30e4be00d7258aa756fadf188d4e4213f75d22d6b1',
    ('92',(1,2)):'c4a881a41764dbfa630b53edac20a0ece1f65a94af99886688260f70f9120abb',
}


if __name__=='__main__':
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rebuild',action='store_true',help='Rebuild the mixed ledgers and compare all four digests')
    parser.add_argument('--controls',action='store_true',help='Recheck the equal-tick controls')
    args = parser.parse_args()
    if args.rebuild:
        check(rebuild()==PINS,'REBUILD_DRIFT')
    if args.controls:
        controls()
    print(analyze(PINS))
