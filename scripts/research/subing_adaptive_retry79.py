"""One additional consecutive minute after a failed quote, on unchanged JM76 openings."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256

from scripts.research import subing_adaptive_grace54 as grace
from scripts.research import subing_adaptive_trend76 as trend
from scripts.research import subing_adaptive_friction78 as friction
from scripts.research import subing_adaptive_tail64 as sensitivity

chain = trend.chain
read,store,wire,digest,AT = chain.read,chain.store,chain.wire,chain.digest,chain.timing.AT
PLAN = 'd619a16c7846cd35bbbc68a72579252a381dd0eece927c8cd04b35eba34b9c2f'
SOURCE = '79675df0afe4ab6d6a0f3d6af612799372ae72049a9d5de7c747d29a31750b10'
VERSION = 'subing_jm_long_aligned_retry_one_minute_v1'
OUTPUT = chain.ROOT/'output/subing-adaptive-79/retry'
TICKS = (1,2)


def require(ok,reason):
    if not ok:
        raise ValueError('RETRY79_'+reason)


def protocol():
    raw = (chain.ROOT/'docs/research/subing-adaptive-retry79.md').read_bytes()
    prefix,marker,_ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(prefix).hexdigest()==PLAN,'PLAN')
    trend.protocol()


def parent(ticks):
    base = read(chain.OUTPUT/'accounts',chain.PINS[chain.PROBE,ticks])
    chain.verify(chain.PROBE,ticks,base)
    return trend.load('long',ticks,base)


class Account(grace.Account):
    omitted = frozenset()

    def _grant_if_only_quote_blocks(self,row,request):
        if self.positions or self.pending_exits:
            return None
        if (request.contract,request.side,request.confirmed_at) in self.omitted:
            return None
        return super()._grant_if_only_quote_blocks(row,request)


def prepare():
    protocol()
    q = chain.h.prepare(market_only=True)
    require(trend.freeze(q)==trend.DESIGN,'FROZEN_MARKET')
    return q


def build(prepared,ticks,omitted=()):
    protocol()
    require(ticks in TICKS and (not omitted or ticks==2),'GROUP')
    pin,control = parent(ticks)
    run = trend.Replay(prepared,'long',ticks,trend.bundle('long'))
    old = run.book
    require(not old.tape and run.signal_hash==control['signals'] and run.proof==control['proof']
            and wire(list(run.rows.values()))==control['signal_decisions'] and
            sum(r['action'].startswith('OPEN_') for r in run.rows.values())==253,'INPUTS')
    keys = frozenset(omitted)

    class Diagnostic(Account):
        # base.audit uses the same class for command-by-command recovery.
        omitted = keys

    arm = 'omitted_after_review' if keys else 'one_more_minute'
    run.policy = ':'.join((VERSION,PLAN,arm,grace.VERSION,run.policy))
    identity = digest((pin,old.run_id,run.policy,sorted(keys)))
    run.book = (Diagnostic if keys else Account)(identity,old.policy,calendar=old.calendar)
    report = chain.h.c.audited_report(run.drive())
    report.update(protocol=PLAN,parent=pin,source=SOURCE,proof=run.proof,execution_variant=arm,
                  management_policy=chain.management.POLICY,
                  fee_factor=D(1),slippage_ticks=ticks,omitted=sorted(keys),grace=grace.grant_report(run))
    result = store(OUTPUT/'accounts',report).stem
    print(ticks,result,report['settled_net'],len(report['grace']),flush=True)
    return result


def focus():
    report = read(friction.OUTPUT,SOURCE)
    edge = report['edges']['long']['2']
    require(report['protocol']==friction.PLAN and edge['accounts'][1]==trend.PINS['long',2],'FOCUS_SOURCE')
    chosen = {tuple(r['anchor']):r for r in edge['rows'] if r['group'].startswith('QUOTE_EXCLUSION_')}
    require(len(chosen)==54 and all(r['low']['terminal']['status']=='FILLED' and
            r['high']['terminal']['reason']==grace.QUOTE_REJECTED for r in chosen.values()),'FOCUS')
    return chosen


def restored(before,after):
    retry = chain.grid.retry
    old,events,_ = retry.attempts(before)
    new,receipts,requests = retry.attempts(after)
    require(old.keys()==new.keys() and len(old)==253,'OPPORTUNITIES')
    orders = {a['request_id']:key for key,a in new.items() if 'request_id' in a}
    require(orders.keys()==requests.keys(),'ISSUED')
    recovered = {}
    for grant in after['grace']:
        identity = grant['decision_id']
        key = orders[identity]
        rejected = retry.rejection_evidence(old[key],events)
        if grant['terminal']=='FILLED' and rejected and rejected['at']==grant['initial']['at']:
            require(key not in recovered and receipts[identity][-1]['status']=='FILLED','RESTORED')
            recovered[key] = grant
    return recovered


def winners(before,after,market):
    actual = restored(before,after)
    rounds = chain.grid.audit_rounds(after,market,D(1),2)
    candidates = []
    for key,grant in actual.items():
        contract,side,stamp = key
        path = rounds[contract,side,AT(stamp)]
        if path.settled>0:
            candidates.append((path.settled,(contract,side,AT(grant['known_at']))))
    return sorted(candidates,key=lambda pair:(-pair[0],pair[1]))[:2]


ACCOUNTS = {1:'78f18221b601af8165fbfea2a61a7c77746b4e00874b547f6e47546f06690ed9',
            2:'54f3d605b96616adb1c93c0450055aa6db9c6086305cbe36b6a3cb0303306af5'}
TAIL = 'cce9ec8e34d2eea5f0ceeae7148729e06794bb1579b1db4df7b5230c9fb0435a'


def load(ticks,pin,omitted=()):
    identity,before = parent(ticks)
    r = read(OUTPUT/'accounts',pin)
    arm = 'omitted_after_review' if omitted else 'one_more_minute'
    version = ':'.join((VERSION,PLAN,arm,grace.VERSION,before['version']))
    require(pin==(TAIL if omitted else ACCOUNTS[ticks]) and (not omitted or ticks==2)
            and r['version']==version and r['parent']==identity and r['execution_variant']==arm
            and r['protocol']==PLAN and r['source']==SOURCE and r['omitted']==wire(sorted(omitted))
            and not r['withheld'] and r['run_id']!=before['run_id'] and all(r[k]==before[k] for k in
            ('terms','factors','minute_count','switches','window','mode','management_policy',
             'fee_factor','costs','lane','slippage_ticks','signal_decisions','signals','scale','proof')),'IDENTITY')
    return before,r


def audit(book,ticks,market,minutes):
    if 'grace' not in book:
        return trend.pairs.audit(book,ticks,market,minutes)
    paths = chain.grid.audit_rounds(book,market,D(1),ticks)
    plans = chain.pause.legs.check_plans(book,market,(ticks,ticks))
    risk = chain.pause.legs.frag.recognize_risk(book,paths)
    proof = chain.pause.audit(book,minutes,coords=(ticks,ticks))
    require(len(risk['halts'])==len(proof['halts']) and
            len(risk['recoveries'])==len(proof['reviews']),'REVIEWS')
    return dict(p6=plans,pauses=len(proof['halts']),reviews=len(proof['reviews']),
                pause_proof=digest(proof),filled=len(paths),grants=Counter(g['terminal'] for g in book['grace']),
                **chain.coverage(book,paths),**chain.timing.metrics(book,market.execution,market)),paths


def group(rows):
    return dict(count=len(rows),positive=sum(r['net']>0 for r in rows),
                net=sum((r['net'] for r in rows),D(0)),outcomes=Counter(r['after'] for r in rows))


def explain(diff,direct,fixed):
    buckets = defaultdict(list)
    matched,other = [],[]
    seen = set()
    for row in diff['rows']:
        contract,side,at = row['key']
        key = contract,side,at.isoformat()
        require(key not in seen and row['kind'] not in ('ADDED','REMOVED'),'PAIR')
        seen.add(key)
        kind = row['kind']
        if key in direct:
            require(kind=='UNLOCKED' and row['before']==grace.QUOTE_REJECTED,'DIRECT')
            kind = 'DIRECT_RETRY'
        if key in fixed:
            require(row['before']==grace.QUOTE_REJECTED,'FOCUS_REJECTION')
            matched.append(row)
        else:
            other.append(row)
        buckets[kind].append(row)
        row.update(path_change=kind,prior_focus=key in fixed)
    require(set(fixed)<=seen and set(direct)<=seen and len(seen)==253 and
            group(matched)['net']+group(other)['net']==diff['net'],'COVERAGE')
    return dict(paths={k:group(v) for k,v in buckets.items()},focus=group(matched),outside=group(other))


def compare(q):
    market,minutes = chain.grid.retry.Market(q[0]),chain.pause.s57.Market(q[0])
    result = {}
    for t in TICKS:
        control,trial = load(t,ACCOUNTS[t])
        accounts = dict(control=control,retry=trial)
        first = min(AT(g['initial']['at']) for g in trial['grace'])
        prefix = dict(retry=sensitivity.prefix(control,trial,first))
        fixed = focus() if t==2 else {}
        amounts = []
        if t==2:
            amounts = winners(control,trial,market)
            keys = {key for _,key in amounts}
            _,accounts['tail'] = load(t,TAIL,keys)
            selected = [g for g in trial['grace'] if (g['contract'],g['side'],AT(g['known_at'])) in keys]
            require(len(selected)==len(keys)==2,'SELECTION')
            prefix['tail'] = sensitivity.prefix(trial,accounts['tail'],min(AT(g['initial']['at']) for g in selected))
        stats,books,changes = {},{},{}
        for name,r in accounts.items():
            stats[name],paths = audit(r,t,market,minutes)
            books[name] = r,paths
        for name in list(books)[1:]:
            change = trend.pairs.compare(books['control'],books[name],t,market,stats['control'],stats[name])
            change.update(explain(change,restored(control,accounts[name]),fixed))
            changes[name] = change
        if t==2:
            removed = trend.pairs.compare(books['retry'],books['tail'],t,market,stats['retry'],stats['tail'])
            removed['indirect'] = removed['net']+sum(a for a,_ in amounts)
            require(changes['tail']['net']==changes['retry']['net']+removed['net'],'CONCENTRATION')
            changes['removal'] = removed
        result[str(t)] = dict(prefix=prefix,accounts=stats,changes=changes,removed=amounts)
    return store(OUTPUT,dict(protocol=PLAN,source=SOURCE,accounts=ACCOUNTS,tail=TAIL,results=result)).stem


SUMMARY = '7f55af24ddea0e97d229fa2b59f821f47fd628263a6a99ded8b1c10eb292de8c'


def study(*,rerun=False):
    q = prepare()
    if rerun:
        for ticks in TICKS:
            require(build(q,ticks)==ACCOUNTS[ticks],'REPLAY')
        before,after = load(2,ACCOUNTS[2])
        selected = winners(before,after,chain.grid.retry.Market(q[0]))
        require(build(q,2,[k for _,k in selected])==TAIL,'REPLAY_TAIL')
    require(compare(q)==SUMMARY,'ATTRIBUTION')
    return SUMMARY


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rerun',action='store_true')
    print(study(**vars(parser.parse_args())))
