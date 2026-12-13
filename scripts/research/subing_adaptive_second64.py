"""Same-session, original-order quote retry on the two frozen JM joint accounts."""
from collections import Counter, defaultdict
from dataclasses import replace
from decimal import Decimal as D
from hashlib import sha256

from guiyi_quant.subing_one_lot.portfolio import required_margin
from guiyi_quant.subing_original.account import _direction, _known_bounds, _quote
from scripts.research import subing_adaptive_fragility63 as fragility
from scripts.research import subing_adaptive_grace54 as grace
from scripts.research import subing_adaptive_streak57 as streak

base, history, joint, friction, timing, w, c = (fragility.base, fragility.history, fragility.joint,
                                              fragility.friction, fragility.timing, fragility.w, fragility.c)
AT, ZERO = fragility.AT, D(0)
retry = friction.retry
PLAN = '5a72d8475f0c5392fc23b6d585609b3740ce9de03c0d1c50f508a3c757967db1'
SOURCE = '9fb1e5d0b633b923233b902ca5440ccee30ef0785f1be4563276166e251adeed'
OUTPUT = friction.ROOT/'output/subing-adaptive-64/second'
DIRECT = 'FIRST_QUOTE_RESTORED'
OTHER = 'RETRY_AFTER_CHANGED_PATH'


def check(ok, why):
    if not ok:
        raise ValueError('SECOND64_' + why)


def protocol():
    raw = (friction.ROOT/'docs/research/subing-adaptive-second64.md').read_bytes()
    body, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(body).hexdigest()==PLAN,'PLAN')
    refs = fragility.protocol()
    source = friction.holding.read(fragility.OUTPUT,SOURCE)
    check((source['protocol'],source['source'])==(fragility.PLAN,fragility.SOURCE) and
          all(source['books'][str(ticks)]['account']==refs[ticks][0] for ticks in refs),'SOURCE')
    examples = {tuple(row['anchor']):row for row in source['rounds'] if row['mechanism']==fragility.DIRECT}
    check(len(examples)==53 and all(row['group']==fragility.LOSS and row['before']['state']['status']=='FILLED' and
          row['after']['state']['status']==grace.QUOTE_REJECTED for row in examples.values()),'FIXED_EXAMPLES')
    return refs,examples


class Account(grace.Account):
    def _grant_if_only_quote_blocks(self, row, request):
        if self.positions or self.pending_exits:
            return None
        return super()._grant_if_only_quote_blocks(row,request)

    def _fill_open(self, row, received):
        bar = row.execution.bar
        order = self.pending_opens[bar.physical_contract]
        # The older boundary applies to the initial executable minute only.
        # Grace itself binds the retry to that session, including its last minute.
        if order.decision_id not in self._grace_pending and joint._has_original_context(self,row,order):
            signal = self.plans[order.decision_id][0].bar_end
            if not timing.fits(self._active_session(bar),signal,bar.bar_end):
                del self.pending_opens[order.contract]
                self._event(order.decision_id,order.contract,received,'EXPIRED',timing.OUTSIDE)
                return
        super()._fill_open(row,received)


def replay(prepared, late, ticks, digest, reference, waits):
    run = history.Replay(prepared,'rank59','base',late)
    book = run.book
    run.rows = joint.filt.filtered(run.rows,waits)
    run.signal_hash = w.payload_hash(list(run.rows.values()))
    check(run.signal_hash==reference['signals'] and run.scale_hash==reference['scale'] and
          c.short._wire(list(run.rows.values()))==reference['signal_decisions'] and
          not book.tape,'REFERENCE_SIGNALS')
    run.policy = reference['version'] + ':' + PLAN
    run.profile = friction.key(D(1),ticks)
    run.arm = reference['arm']
    identity = w.payload_hash((reference['run_id'],run.policy,grace.PLAN,retry.PLAN,ticks))
    run.book = Account(identity,replace(book.policy,slippage_ticks=ticks),calendar=book.calendar)
    account = c.audited_report(run.drive())
    account.update(protocol=PLAN,parent=digest,source=SOURCE,fee_factor=D(1),slippage_ticks=ticks,
                   grace=grace.grant_report(run))
    return base.entry.store(OUTPUT/'accounts',account).stem


def price_proof(g, row, request, ticks, key):
    bar, terms = row.execution.bar,row.execution.facts
    quote = grace.quote_record(row,request,ticks)
    for k in ('at','quote','open','low','high','close','volume'):
        observed = AT(g[k]) if k=='at' else D(g[k])
        check(quote[k]==observed,'QUOTE_VALUE_'+key+'_'+k)
    for k in ('quote_reason','source','terms','minimum','maximum'):
        check(quote[k]==g[k],'QUOTE_ID_'+key+'_'+k)
    return bar,terms,quote['quote'],quote['quote_reason']


def grant_proof(account, market, ticks, clocks, snapshots, risk):
    attempts,events,requests = retry.attempts(account)
    by_id = {r['request_id']:r for r in attempts.values() if 'request_id' in r}
    pause_events = [(x['at'],True) for x in risk['halts']]
    pause_events.extend((AT(x['evidence']['known_at']),False) for x in risk['recoveries'] if x['allowed'])
    pause_events.sort()
    grants = {}
    for returned in account['grace']:
        identity = returned['decision_id']
        raw = requests[identity]
        attempt = by_id[identity]
        key = retry.anchor(attempt)
        start, due = AT(returned['initial']['at']),AT(returned['due'])
        first = market.rows[returned['contract'],start]
        raw_order = base.journal._command(dict(kind='SubmitOpenings',value=dict(confirmed_at=raw['confirmed_at'],requests=[raw])))
        order, = raw_order.requests
        bar,terms,price,reason = price_proof(returned['initial'],first,order,ticks,'FIRST')
        sid = clocks[AT(attempt['at'])]
        signal_known = AT(attempt['known_at'])
        session_start = AT(returned['session'])
        session_end = market.sessions[order.contract,bar.trading_day,session_start]
        check(key not in grants and order.confirmed_at==AT(returned['known_at'])==signal_known and
              (order.contract,order.side,order.quantity,order.risk_stop)==
              (returned['contract'],returned['side'],returned['quantity'],D(returned['stop'])) and
              first.active_rank1 and bar.session_open_at==session_start and str(bar.trading_day)==returned['trading_day'] and
              sid['same'] and sid['first']==start and due==start+grace.MINUTE and due<=session_end and
              start>max(signal_known,first.facts_known_at),'ORIGINAL_ORDER_CLOCK')
        basis,plan = account['projections']['opening_plans'][identity]
        gap = _direction(order.side)*(price-order.risk_stop)
        opening_cost = (terms.fees.amount('open',price,terms.multiplier) +
                        terms.tick_size*ticks*terms.multiplier)*order.quantity
        exposed = gap*terms.multiplier*order.quantity+opening_cost
        state = snapshots[start]
        streak_at_grant = next((paused for when,paused in reversed(pause_events) if when<=start),False)
        check(reason==grace.QUOTE_REJECTED and order.protective_stop and not state['lots'] and not state['guarded'] and
              not streak_at_grant and state['day_start']>0 and state['known_at']<=start and
              _known_bounds(first,order.quantity) is None and
              bar.volume>=order.quantity and order.quantity==4*first.minimum_order and
              min(gap,_direction(order.side)*(bar.close-order.risk_stop))>0 and
              (basis['contract'],basis['side'],plan['status'],D(plan['formula_price']),plan['target_lots']) ==
              (order.contract,order.side,'P6_RISK_ESTIMATED',order.risk_stop,order.quantity) and
              terms.limit_down<=order.risk_stop<=terms.limit_up and D(plan['target_loss'])>0 and exposed.is_finite() and exposed>0 and
              all(terms.limit_down<=D(plan[p])<=terms.limit_up and D(plan[p])%terms.tick_size==0
                  for p in ('execution_protection','exit_with_slippage')) and
              order.quantity*required_margin(price,terms,order.side)<=
              (state['equity']-opening_cost)*base.ResearchPolicy(('jm',)).margin_fraction,'GRANT_ONLY_PRICE')
        receipts = events[identity]
        wait, = (e for e in receipts if (e['status'],e['reason'])==('WAITING',grace.WAIT))
        tail, = (e for e in receipts if e['status'] in timing.TERMINAL)
        check(AT(wait['at'])==start and AT(tail['at'])==AT(returned['terminal_at']) and
              (tail['status'],tail['reason'])==(returned['terminal'],returned['reason']),'GRANT_RECEIPTS')
        second = market.rows.get((order.contract,due))
        if 'retry' not in returned:
            check(tail['status'] in ('EXPIRED','CANCELLED'),'MISSING_RETRY')
        else:
            check(second is not None and second.active_rank1,'RETRY_PHYSICAL')
            other,facts,price,quote_result = price_proof(returned['retry'],second,order,ticks,'SECOND')
            check(other.trading_day==bar.trading_day and other.session_open_at==session_start and
                  due==AT(tail['at']) and due>max(second.facts_known_at,signal_known),'RETRY_CLOCK')
            post = snapshots[due]
            check((post['lots'],post['inventory'])==((order.quantity,order.contract) if tail['status']=='FILLED'
                                                      else (0,None)), 'RETRY_SINGLE_BOOK_INVENTORY')
            if tail['status']=='FILLED':
                leg, = (item for item in account['fills'] if item['decision_id']==identity)
                check(quote_result is None and _known_bounds(second,order.quantity) is None and
                      other.volume>=order.quantity and _direction(order.side)*(other.close-order.risk_stop)>0 and
                      (AT(leg['fill_at']),D(leg['price']),leg['quantity'],D(leg['fee']))==
                      (due,price,order.quantity,order.quantity*facts.fees.amount('open',price,facts.multiplier)), 'RETRY_FILL')
            elif tail['reason']==grace.QUOTE_REJECTED:
                check(quote_result==grace.QUOTE_REJECTED,'RETRY_REJECT_FACTS')
        grants[key] = dict(quote_before=returned['initial'],quote_after=returned.get('retry'),
                           account_checks=dict(equity=state['equity'],opening_cost=opening_cost,exposure=exposed),
                           contract=order.contract,known_at=signal_known,original=key,request=raw,decision=identity,
                           terminal=tail,session_end=session_end,events=receipts)
    return grants


def path_bucket(before, after, proof):
    if proof is None or proof['terminal']['status']!='FILLED':
        return after['group']
    if before['status']==grace.QUOTE_REJECTED and before['at']==AT(proof['quote_before']['at']):
        return DIRECT
    return OTHER


def attribution(before, after, old_rounds, new_rounds, market, ticks, grants, examples):
    compared = timing.compare(before,after,old_rounds,new_rounds,market,ticks,ticks)
    fixed, expanded = {},[]
    groups = defaultdict(lambda:dict(count=0,cash=ZERO,settlement=ZERO))
    for pair in compared['rows']:
        key = pair['anchor']
        wire_key = key[0],key[1],key[2].isoformat()
        proof = grants.get(wire_key)
        old,new = old_rounds.get(key),new_rounds.get(key)
        original,candidate = pair['before'],pair['after']
        label = path_bucket(original,pair,proof)
        if old and new:
            unchanged = old.shape==new.shape and old.settled==new.settled and old.realized==new.realized
            if label=='COMMON':
                label = 'IDENTICAL_PATH' if unchanged else 'CHANGED_COMMON_PATH'
        values = fragility.difference(fragility.economics(old),fragility.economics(new))
        check(values['net']==pair['delta'],'SIGNAL_BRIDGE')
        group = groups[label]
        group['count']+=1
        group['cash']+=values['cash']
        group['settlement']+=values['net']
        record = dict(**pair,mechanism=label,economics=values,grant=proof,
                      before_legs=old.legs if old else (),after_legs=new.legs if new else ())
        if wire_key in examples:
            example = examples[wire_key]
            check(original['status']==example['before' if ticks==1 else 'after']['state']['status'] and
                  (old.settled if old else ZERO)==D(example['before' if ticks==1 else 'after']['net']),'53_EXACT_REPLAY_PARENT')
            fixed[wire_key] = record
        expanded.append(record)
    counts = Counter(r['after']['status'] for r in fixed.values())
    check(fixed.keys()==examples.keys() and sum(counts.values())==53,'53_COVERAGE')
    fixed_net = sum((x['delta'] for x in fixed.values()),ZERO)
    delta = D(after['settled_net'])-D(before['settled_net'])
    cash = D(after['daily'][-1]['cash'])-D(before['daily'][-1]['cash'])
    check(sum(r['settlement'] for r in groups.values())==delta and sum(r['cash'] for r in groups.values())==cash and
          sum(x['delta'] for x in expanded if x['anchor'][0:2]+(x['anchor'][2].isoformat(),) not in fixed)==delta-fixed_net,
          'BOOK_BRIDGE')
    before_q = sum(r['before']['status']==grace.QUOTE_REJECTED for r in expanded)
    restored = [r for r in fixed.values() if r['after']['status']=='FILLED']
    return dict(fixed=dict(rows=list(fixed.values()),filled=len(restored),states=counts,
                           actual_same_minute_restored=sum(r['mechanism']==DIRECT for r in fixed.values()),
                           net_delta=fixed_net,other_net_delta=delta-fixed_net),
                all_signals=expanded,mechanisms=groups,before_quote_rejects=before_q,
                realized_delta=cash,floating_delta=delta-cash,net_delta=delta,
                p7=compared['p7'],recoveries=compared['recoveries'])


def study():
    refs,examples = protocol()
    prepared = history.prepare()
    ex = prepared[0]
    market = retry.Market(ex)
    risk_market = streak.Market(ex)
    base_accounts,late,_,narrow = joint.protocol()
    source_rows = joint.geometry(base_accounts[1][1])
    clocks = joint.read_clock(source_rows,market)
    check(all(q['same']==q['prior_rule'] for q in clocks.values()),'BOUNDARY_PARITY')
    waits,_,_ = joint.prove_filter(prepared,source_rows,narrow)
    results = {}
    for ticks,(parent,old) in refs.items():
        digest = replay(prepared,late,ticks,parent,old,waits)
        report = friction.holding.read(OUTPUT/'accounts',digest)
        print('replayed',ticks,digest,report['settled_net'],flush=True)
        joint.verify_report(report,old,old['signal_decisions'],market)
        check((report['protocol'],report['source'],report['parent'],report['slippage_ticks'],D(report['fee_factor']))==
              (PLAN,SOURCE,parent,ticks,1),'CANDIDATE_IDENTITY')
        first,second = (friction.audit_rounds(r,market,D(1),ticks) for r in (old,report))
        risk = fragility.recognize_risk(report,second)
        legs = defaultdict(list)
        for leg in report['fills']:
            legs[AT(leg['fill_at'])].append(leg)
        focus = {AT(g['initial']['at']) for g in report['grace']}
        focus.update(AT(g['retry']['at']) for g in report['grace'] if 'retry' in g)
        snapshots,_,_ = streak.funding(report,risk_market,legs,focus)
        grants = grant_proof(report,market,ticks,clocks,snapshots,risk)
        b,s = (timing.metrics(r,ex,market) for r in (old,report))
        comparison = attribution(old,report,first,second,market,ticks,grants,examples)
        quarters = [dict(end=a['end'],before=a['net'],after=z['net'],delta=z['net']-a['net'])
                    for a,z in zip(b['quarters'],s['quarters'],strict=True)]
        check(sum(q['delta'] for q in quarters)==comparison['net_delta'] and len(grants)==len(report['grace']),'TOTALS')
        results[str(ticks)] = dict(parent=parent,account=digest,before=b,after=s,quarters=quarters,
                                  round_risk=risk,grants=list(grants.values()),**comparison)
        print('audited',ticks,len(grants),comparison['fixed']['filled'],comparison['net_delta'],flush=True)
    return base.entry.store(OUTPUT,dict(protocol=PLAN,source=SOURCE,joint=fragility.SOURCE,results=results))


if __name__=='__main__':
    print(study())
