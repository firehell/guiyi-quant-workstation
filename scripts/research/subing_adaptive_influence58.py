"""Ex-post single-event sensitivity. No change to any reusable trading policy."""
from hashlib import sha256

from scripts.research import subing_adaptive_retry58 as r

c = r.continuous
PLAN = '9923ef9ae75ea903ecfb57e1ca6b15b51bd68d31dedc4d996846d62ca96a93be'
SOURCE = '49d3b57c275d6810fcf3c674ace1912d5d58a2c3510d39361dae5ed3d9e2c108'
OUTPUT = r.OUTPUT.parent/'influence'
VERSION = 'ex_post_one_retry_omitted_58_v1'
COSTS = ('medium','high')


def check(ok, reason):
    if not ok:
        raise ValueError('INFLUENCE58_'+reason)


def target(request, at):
    contract,side,t = r.FOCUS
    signal = r.AT(t)
    return (request.contract,request.side,request.confirmed_at,at)==(
        contract,side,signal+c.base.p9.TICK,signal+r.grace.MINUTE)


class WithoutOneGrant(r.grace.Account):
    def _grant_if_only_quote_blocks(self, row, request):
        ordinary = super()._grant_if_only_quote_blocks(row,request)
        if ordinary and target(request,row.execution.bar.bar_end):
            return None
        return ordinary


def closed_net(legs):
    check(legs and legs[0][2]=='OPEN' and all(x[2]!='OPEN' for x in legs[1:])
          and legs[0][3]==sum(x[3] for x in legs[1:]), 'UNFINISHED')
    return sum((r.D(x[7])-r.D(x[5]) for x in legs), r.ZERO)


def bridge(full,omitted,old,market):
    registry = r.attempts(omitted)
    grants = r.grant_audit(omitted,market,registry)
    signal = r.FOCUS[2]
    before = c.rounds(full)
    after = c.rounds(omitted)
    refusal = r.rejection_evidence(registry[0][r.FOCUS],registry[1])
    original,events,_ = r.attempts(old)
    first = r.rejection_evidence(original[r.FOCUS],events)
    grant, = (x for x in full['grace'] if x['decision_id']==r.attempts(full)[0][r.FOCUS]['request_id'])
    check(grant['terminal']=='FILLED' and r.FOCUS in before and r.FOCUS not in after and
          r.FOCUS not in grants and first and refusal and
          first['at']==refusal['at']==grant['initial']['at'], 'ISOLATION')
    def prefix(rounds):
        return {key:legs for key,legs in rounds.items() if key[2]<signal}
    def daily(account):
        return [(d['day'],d['equity'],d['cash']) for d in account['daily'] if d['at']<signal]
    check(prefix(before)==prefix(after) and daily(full)==daily(omitted) and
          [(x['at'],x['current'],x['previous']) for x in market.rolls(full)]==
          [(x['at'],x['current'],x['previous']) for x in market.rolls(omitted)], 'PREFIX')
    details = r.attribution(full,omitted,registry,grants)
    focal, = (x for x in details['path_changes'] if (x['contract'],x['side'],x['signal'])==r.FOCUS)
    check(focal['kind']=='REMOVED' and focal['realized_delta']==-closed_net(before[r.FOCUS]),'FOCUS')
    total = r.D(omitted['settled_net'])-r.D(old['settled_net'])
    arithmetic = r.D(full['settled_net'])-r.D(old['settled_net'])+focal['realized_delta']
    other = sum((x['realized_delta'] for x in details['path_changes'] if x!=focal),r.ZERO)
    check(total==arithmetic+other+details['floating_change'],'BRIDGE')
    return dict(original_net=old['settled_net'],full_net=full['settled_net'],net=omitted['settled_net'],
                without_by_subtraction=arithmetic,without_by_replay=total,other_cash=other,
                floating_change=details['floating_change'],paths=details['path_changes'],rejected=refusal)


def study():
    raw = (r.ROOT/'docs/research/subing-adaptive-influence58.md').read_bytes()
    check(sha256(raw.split('\n## 结果\n'.encode(),1)[0]).hexdigest()==PLAN,'PLAN')
    parents = r.protocol()
    original = r.holding.read(r.OUTPUT,SOURCE)
    check(original['protocol']==r.PLAN and original['source']==r.SOURCE, 'SOURCE')
    inputs = c.prepare()
    ex = inputs[0]
    market = r.Market(ex)
    results = {}
    for cost in COSTS:
        pair = original['results'][cost]
        old = r.holding.read(c.OUTPUT/'accounts',parents[cost])
        full = r.holding.read(r.OUTPUT/'accounts',pair['account'])
        run = c.Replay(inputs,'ref','short',cost)
        check(old['run_id']==run.book.run_id and pair['parent']==full['parent']==parents[cost]
              and old['signals']==run.signal_hash==full['signals'], 'PARENT')
        run.policy += ':'+VERSION+':'+PLAN
        identity = c.w.payload_hash((full['run_id'],PLAN,SOURCE))
        run.book = WithoutOneGrant(identity,run.book.policy,calendar=run.book.calendar)
        body = c.audited_report(run.drive())
        body.update(protocol=PLAN,source=SOURCE,parent=pair['account'],grace=r.grace.grant_report(run))
        digest = c.base.entry.store(OUTPUT/'accounts',body).stem
        new = r.holding.read(OUTPUT/'accounts',digest)
        check(new['run_id']==identity and all(full[k]==new[k] for k in (
            'terms','factors','signals','signal_decisions','minute_count','scale','mode','arm','costs')), 'PAIRED')
        r.cost52.trace(new,market.rows,market.end,ex.settlement[market.end.execution.bar.trading_day])
        results[cost] = dict(account=digest,summary=c.w.inspect(new,market.end),
                             relative_dd=c.equity_path(new,ex),**bridge(full,new,old,market))
    return c.base.entry.store(OUTPUT,dict(protocol=PLAN,source=SOURCE,focus=r.FOCUS,results=results))


if __name__=='__main__':
    print(study())
