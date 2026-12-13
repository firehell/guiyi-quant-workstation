"""One-minute original-order grace on the frozen ref/short continuous accounts."""
from bisect import bisect_right
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_one_lot.portfolio import required_margin
from guiyi_quant.subing_original.account import OriginalAccount, _direction, _known_bounds, _quote
from scripts.research import subing_adaptive_continuous56 as continuous
from scripts.research import subing_adaptive_cost52 as cost52
from scripts.research import subing_adaptive_grace54 as grace
from scripts.research import subing_adaptive_holding53 as holding

ROOT = continuous.w.f.ROOT
OUTPUT = ROOT/'output/subing-adaptive-58/retry'
SOURCE = '212cd7ca537afd5a74a10f9118878b61334d280c8b5c68b20270438988d44fb4'
PLAN = '9237ea149556de236ebd62fd02c0abe34d0827fca0e6492dbcdfff20fb75d92e'
VERSION = 'subing_adaptive58_continuous_one_minute_retry_v1'
COSTS = tuple(cost52.PROFILES)
FOCUS = ('JM2501','LONG','2024-09-26T06:00:00+00:00')
AT = continuous.AT
ZERO = D(0)


def require(ok, reason):
    if not ok:
        raise ValueError('RETRY58_' + reason)


def protocol():
    raw = (ROOT/'docs/research/subing-adaptive-retry58.md').read_bytes()
    fixed, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(fixed).hexdigest() == PLAN, 'PLAN')
    grace.protocol()
    frozen = holding.read(continuous.OUTPUT,SOURCE)
    require((frozen['protocol'],frozen['version'],tuple(frozen['terms']),tuple(frozen['folds'])) ==
            (continuous.PLAN,continuous.VERSION,tuple(continuous.w.TERMS.values()),
             tuple(continuous.w.FOLDS.values())), 'SOURCE')
    parents = {r['cost']:r['account'] for r in frozen['groups'] if (r['arm'],r['mode'])==('ref','short')}
    require(set(parents)==set(COSTS) and len(set(parents.values()))==3, 'COST_SCOPE')
    return parents


def run_account(prepared, cost, parent_id):
    parent = holding.read(continuous.OUTPUT/'accounts',parent_id)
    run = continuous.Replay(prepared,'ref','short',cost)
    require(parent['run_id']==run.book.run_id and parent['signals']==run.signal_hash and
            parent['scale']==run.scale_hash and parent['signal_decisions']==continuous.short._wire(list(run.rows.values())),
            'PARENT_BEFORE_DRIVE')
    run.policy += ':' + VERSION + ':' + PLAN
    old = run.book
    run.book = grace.Account(continuous.w.payload_hash((old.run_id,PLAN,grace.PLAN)),old.policy,calendar=old.calendar)
    report = continuous.audited_report(run.drive())
    report.update(protocol=PLAN,source=SOURCE,parent=parent_id,grace=grace.grant_report(run))
    return continuous.base.entry.store(OUTPUT/'accounts',report).stem


def anchor(row):
    return row['contract'],row['side'],row['at']


def attempts(report):
    records = {anchor(row):row for row in report['attempts']}
    require(len(records)==len(report['attempts']), 'ATTEMPT_ANCHOR')
    events = defaultdict(list)
    requests = {}
    for row in report['order_events']:
        events[row['decision_id']].append(row)
    for item in report['ledger_commands']:
        command = item['command']
        if command['kind']=='SubmitOpenings':
            for request in command['value']['requests']:
                key = request['decision_id']
                require(key not in requests, 'SUBMITTED_MORE_THAN_ONCE')
                requests[key] = request
    return records,events,requests


def rejection_evidence(attempt, events):
    key = attempt.get('request_id')
    if key is not None:
        order = events[key]
        if order and (order[-1]['status'],order[-1]['reason'])==('REJECTED',grace.QUOTE_REJECTED):
            return order[-1]
    return None


class Market:
    def __init__(self, execution):
        self.execution = execution
        self.rows = {}
        active = defaultdict(list)
        self.sessions = {}
        for row in execution.minutes:
            bar = row.execution.bar
            key = bar.physical_contract,bar.bar_end
            require(key not in self.rows, 'MARK_DUPLICATE')
            self.rows[key] = row
            if row.active_rank1:
                active[bar.physical_contract].append(bar.bar_end)
        self.active = dict(active)
        for instrument in execution.calendar:
            for session in instrument.sessions:
                self.sessions[instrument.contract,session.trading_day,session.start] = session.end
        self.end = next(m for m in reversed(execution.minutes) if m.active_rank1)

    def candidate_after(self, contract, known):
        clocks = self.active[contract]
        at = bisect_right(clocks,known)
        return next((key for key in clocks[at:] if OriginalAccount._eligible(self.rows[contract,key],known)),None)

    def rolls(self, report):
        result = []
        for row in report['switches']:
            at, old, new = AT(row['at']),row['previous'],row['current']
            front, back = self.rows[new,at],self.rows[old,at]
            left,right = back.execution.bar,front.execution.bar
            day = right.trading_day
            require(front.active_rank1 and not back.active_rank1 and left.trading_day==day
                    and self.execution.rank1_by_day[day]==new and old!=new and
                    left.physical_contract==back.execution.facts.physical_contract==old and
                    right.physical_contract==front.execution.facts.physical_contract==new and
                    (old,day) in self.execution.physical_settlement and (new,day) in self.execution.physical_settlement,
                    'ROLL_LEGS')
            fills = [leg for leg in report['fills'] if leg['contract']==old and leg['trading_day']==str(day)]
            quantity = sum((leg['quantity'] if leg['action']=='OPEN' else -leg['quantity']
                            for leg in report['fills'] if leg['contract']==old and AT(leg['fill_at'])<=at),0)
            require(quantity==row['remaining'] and all(leg['action']!='OPEN' and
                        leg['execution_source']==self.rows[old,AT(leg['fill_at'])].execution.facts.source_id
                        for leg in fills), 'ROLLOVER_FILL')
            result.append(dict(at=at,previous=old,current=new,remaining=row['remaining'],old_price=left.close,
                               new_price=right.close,old_terms=back.execution.facts.source_id,
                               new_terms=front.execution.facts.source_id,old_fills=fills))
        require(len(result)==6, 'ROLL_COUNT')
        return result


def grant_audit(report, market, registry):
    offered,events,requests = registry
    by_id = {r['request_id']:r for r in offered.values() if 'request_id' in r}
    grants = {}
    rate,ticks = cost52.PROFILES[report['costs']]
    for g in report['grace']:
        key = g['decision_id']
        attempt,request = by_id[key],requests[key]
        k = anchor(attempt)
        require(k not in grants and request['confirmed_at']==attempt['known_at']==g['known_at']
                and request['quantity']==g['quantity']==attempt['planned'] and
                request['contract']==g['contract'] and request['side']==g['side'] and
                D(request['risk_stop'])==D(g['stop']) and request['protective_stop'], 'ORDER_RETAINED')
        first_at, due = AT(g['initial']['at']),AT(g['due'])
        first = market.rows[g['contract'],first_at]
        second = market.rows.get((g['contract'],due))
        bar,terms = first.execution.bar,first.execution.facts
        session = AT(g['session'])
        require(first.active_rank1 and due-first_at==grace.MINUTE
                and market.candidate_after(g['contract'],AT(g['known_at']))==first_at and
                bar.session_open_at==session and str(bar.trading_day)==g['trading_day']
                and due<=market.sessions[g['contract'],bar.trading_day,session], 'GRANT_CLOCK')
        price,reason = _quote(first,g['side'],True,ticks)
        q = g['quantity']
        signed = _direction(g['side'])
        require((price,reason)==(D(g['initial']['quote']),grace.QUOTE_REJECTED) and
                g['initial']['source']==bar.source_identity and g['initial']['terms']==terms.source_id
                and _known_bounds(first,q) is None and bar.volume>=q
                and min(signed*(bar.close-D(g['stop'])),signed*(price-D(g['stop'])))>0, 'ONLY_PRICE')
        previous = [leg for leg in report['fills'] if AT(leg['fill_at'])<=first_at]
        cash = D(1_000_000)+sum((D(leg['gross'])-D(leg['fee']) for leg in previous),ZERO)
        quantity = sum((leg['quantity'] if leg['action']=='OPEN' else -leg['quantity'] for leg in previous))
        opening_cost = (terms.fees.amount('open',price,terms.multiplier)*rate+terms.tick_size*ticks*terms.multiplier)*q
        basis, plan = report['projections']['opening_plans'][key]
        exposure = signed*(price-D(g['stop']))*terms.multiplier*q+opening_cost
        require((basis['contract'],basis['side'],plan['status'],D(plan['formula_price']),plan['target_lots']) ==
                (g['contract'],g['side'],'P6_RISK_ESTIMATED',D(g['stop']),q)
                and D(plan['target_loss'])>0 and exposure.is_finite() and exposure>0 and q==4*first.minimum_order
                and terms.limit_down<=D(g['stop'])<=terms.limit_up and all(
                    terms.limit_down<=D(plan[k])<=terms.limit_up and D(plan[k])%terms.tick_size==0
                    for k in ('execution_protection','exit_with_slippage')), 'ORIGINAL_P6_PLAN')
        require(quantity==0 and q*required_margin(price,terms,g['side']) <=
                (cash-opening_cost)*continuous.base.ResearchPolicy(('jm',)).margin_fraction, 'GRANT_FINANCE')
        order = events[key]
        require(sum((x['status'],x['reason'])==('WAITING',grace.WAIT) for x in order)==1, 'ONE_WAIT')
        if 'retry' in g:
            require(second is not None and second.active_rank1, 'RETRY_PRIMARY_MARK')
            other = second.execution.bar
            retried, reason = _quote(second,g['side'],True,ticks)
            require((other.session_open_at,other.trading_day)==(session,bar.trading_day)
                    and AT(g['retry']['at'])==due and retried==D(g['retry']['quote'])
                    and reason==g['retry']['quote_reason']
                    and g['retry']['source']==other.source_identity
                    and g['retry']['terms']==second.execution.facts.source_id, 'RETRY_QUOTE')
            if g['reason']==grace.QUOTE_REJECTED:
                require(reason==grace.QUOTE_REJECTED and g['terminal']=='REJECTED', 'RETRY_REJECTION')
            if g['terminal']=='FILLED':
                fill, = [leg for leg in report['fills'] if leg['decision_id']==key]
                require(reason is None and _known_bounds(second,q) is None and other.volume>=q and
                        (AT(fill['fill_at']),D(fill['price']),fill['quantity'],fill['fee_kind'])==(due,retried,q,'open')
                        and fill['bar_source']==other.source_identity, 'RETRY_FILL')
        else:
            require(g['terminal'] in ('EXPIRED','CANCELLED'), 'NO_RETRY_TERMINAL')
        grants[k] = g
    return grants


def observed_state(attempt, events):
    if attempt.get('request_id') and events[attempt['request_id']]:
        terminal = next((event for event in events[attempt['request_id']]
                         if event['status'] in ('FILLED','REJECTED','EXPIRED','CANCELLED')),
                        events[attempt['request_id']][-1])
        return terminal['status']+':'+terminal['reason']
    return attempt['status']


def attribution(old, new, registry, grants):
    before,old_events,_ = attempts(old)
    after,new_events,_ = registry
    require(before.keys()==after.keys(), 'ATTEMPT_SET')
    missed = {key:reason for key,row in before.items() if (reason:=rejection_evidence(row,old_events)) is not None}
    direct, other, missing = Counter(),Counter(),Counter()
    for key,g in grants.items():
        if g['terminal']!='FILLED':
            continue
        reason = missed.get(key)
        if reason is not None and reason['at']==g['initial']['at']:
            direct[g['side']] += 1
        else:
            other[observed_state(before[key],old_events)] += 1
    for key in missed.keys()-{k for k,g in grants.items() if g['terminal']=='FILLED'}:
        missing[observed_state(after[key],new_events)] += 1
    paths = continuous.compare_paths([old],new)
    values = Counter()
    for row in paths:
        key = row['contract'],row['side'],row['signal']
        g = grants.get(key)
        prior = missed.get(key)
        restored = g is not None and g['terminal']=='FILLED'
        row['mechanism'] = ('SAME_INITIAL_QUOTE_REJECTION' if restored and prior is not None and
                            prior['at']==g['initial']['at'] else 'RETRY_AFTER_OTHER_PATH' if restored else row['kind'])
        def realized(legs):
            return sum((D(leg[7])-D(leg[5]) for leg in legs or ()),ZERO)
        row['realized_delta'] = realized(row['after'])-realized(row['before'])
        values[row['mechanism']] += row['realized_delta']
    cash = D(new['daily'][-1]['cash'])-D(old['daily'][-1]['cash'])
    require(sum(values.values(),ZERO)==cash,'REALIZED_BRIDGE')
    return dict(grants=len(grants),source_quote_rejections=len(missed),quote_restorations=direct,
                other_retry_fills=other,unrestored=missing,path_changes=paths,realized_by_mechanism=values,
                floating_change=D(new['settled_net'])-D(old['settled_net'])-cash,
                focus=dict(old=continuous.rounds(old).get(FOCUS),candidate=continuous.rounds(new).get(FOCUS),
                           old_state=observed_state(before[FOCUS],old_events),
                           new_state=observed_state(after[FOCUS],new_events),grace=grants.get(FOCUS)))


def evaluate(parents, ids, execution):
    require(set(parents)==set(ids)==set(COSTS) and len(set(ids.values()))==3,'MATRIX')
    market = Market(execution)
    settlement = execution.settlement[market.end.execution.bar.trading_day]
    quarters = [continuous.w.tapes.load_fold(n)['test_days'][-1] for n in continuous.FOLDS]
    results = {}
    for cost in COSTS:
        old = holding.read(continuous.OUTPUT/'accounts',parents[cost])
        new = holding.read(OUTPUT/'accounts',ids[cost])
        require((new['protocol'],new['parent'],new['source'],new['costs'],new['arm'],new['mode']) ==
                (PLAN,parents[cost],SOURCE,cost,'ref','short') and
                new['run_id']==continuous.w.payload_hash((old['run_id'],PLAN,grace.PLAN))
                and new['version']==old['version']+':'+VERSION+':'+PLAN
                and all(old[k]==new[k] for k in ('scale','signals','signal_decisions','factors','terms','minute_count')) and
                [d['day'] for d in new['daily']]==list(map(str,sorted(execution.settlement))), 'BINDING')
        before,after = (continuous.w.inspect(r,market.end) for r in (old,new))
        for r in (old,new):
            cost52.trace(r,market.rows,market.end,settlement)
        r0,r1 = market.rolls(old),market.rolls(new)
        require([(r['at'],r['previous'],r['current']) for r in r0]==
                [(r['at'],r['previous'],r['current']) for r in r1], 'ROLL_IDENTITY')
        registry = attempts(new)
        grants = grant_audit(new,market,registry)
        results[cost] = dict(parent=parents[cost],account=ids[cost],before=before,after=after,
                             before_quarters=continuous.quarterly(old,quarters),after_quarters=continuous.quarterly(new,quarters),
                             before_rolls=r0,after_rolls=r1,relative_dd=continuous.equity_path(new,execution),
                             **attribution(old,new,registry,grants))
    return continuous.base.entry.store(OUTPUT,dict(protocol=PLAN,source=SOURCE,results=results))


if __name__=='__main__':
    source = protocol()
    prepared = continuous.prepare()
    ids = {cost:run_account(prepared,cost,source[cost]) for cost in COSTS}
    print(evaluate(source,ids,prepared[0]))
