"""Concentration and strict-prefix diagnosis of two-tick opening exclusions."""
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import _known_bounds, _quote
from scripts.research import subing_adaptive_exits71 as exits
from scripts.research import subing_adaptive_quotes53 as quotes

AT, ROOT, ZERO = exits.AT,exits.ROOT,exits.ZERO
MINUTE, OUTSIDE = quotes.MINUTE,quotes.REASON
PLAN = 'c3c463f06f7d317f8bfea3b66b642c84607892cb013e5348426b2015af955985'
OUTPUT = ROOT/'output/subing-adaptive-72/pressure'
PARENT = '1795ef771cf861d2d588fae1d0a8d3659db4b68909b48d73c7bf4ca89c76f218'
EARLY_LAST = date(2024,3,31)
LAST = date(2026,3,31)


def check(ok, why):
    if not ok:
        raise ValueError('PRESSURE72_'+why)


def anchor(row):
    contract,side,stamp = row
    return contract,side,AT(stamp) if isinstance(stamp,str) else stamp


def history(signal, market):
    """Only the five completed earlier minutes, omitting the signal endpoint."""
    at, known = AT(signal['at']),AT(signal['confirmed_at'])
    contract,side = signal['contract'],signal['side']
    current = market.rows[contract,at]
    bar = current.execution.bar
    check(current.active_rank1 and bar.bar_end==at and known==at+exits.t.base.p9.TICK and
          max(current.received_at,current.facts_known_at,bar.confirmed_at)<=known,'SIGNAL_CLOCK')
    lots = 4*current.minimum_order if current.minimum_order is not None else None
    past,missing = [],[]
    for n in range(5,0,-1):
        stamp = at-n*MINUTE
        item = market.rows.get((contract,stamp))
        if item is None or not item.active_rank1:
            missing.append((stamp,'MINUTE_UNPROVEN'))
            continue
        prev = item.execution.bar
        if (prev.session_open_at,prev.trading_day)!=(bar.session_open_at,bar.trading_day):
            missing.append((stamp,'OTHER_SESSION'))
            continue
        check((prev.bar_end,prev.physical_contract)==(stamp,contract) and
              max(prev.confirmed_at,item.received_at,item.facts_known_at)<=known and stamp<at,'HISTORY_PREFIX')
        if lots is None or _known_bounds(item,lots) or prev.volume<lots:
            missing.append((stamp,'VOLUME_OR_BOUNDS'))
            continue
        a,b = (_quote(item,side,True,k) for k in (1,2))
        past.append(dict(at=stamp,source=prev.source_identity,terms=item.execution.facts.source_id,
                         one_tick=a,two_ticks=b,weak=a[1] is None and b[1]==OUTSIDE))
    score = sum(int(p['weak']) for p in past) if len(past)==5 else None
    return dict(anchor=(contract,side,at),known_at=known,day=bar.trading_day,score=score,
                flagged=score is not None and score>=3,quantity=lots,records=past,unknown=missing)


def next_quotes(market, request, at):
    first = market.rows[request.contract,at]
    bar = first.execution.bar
    end = market.sessions[request.contract,bar.trading_day,bar.session_open_at]
    head = quotes.point(first,request,2,0)
    check(OUTSIDE in head['blockers'],'FIRST_NATIVE_REJECT')
    rows,cutoff = [],None
    for i in range(1,6):
        stamp = at+i*MINUTE
        if stamp>end:
            cutoff = 'SESSION_END'
            break
        minute = market.rows.get((request.contract,stamp))
        if minute is None or not minute.active_rank1:
            cutoff = 'NO_AUTHORITATIVE_SAME_CONTRACT_MINUTE'
            break
        candidate = minute.execution.bar
        check((candidate.session_open_at,candidate.trading_day,candidate.physical_contract,candidate.bar_end)==
              (bar.session_open_at,bar.trading_day,request.contract,stamp) and
              stamp>max(request.known_at,minute.facts_known_at) and candidate.trading_day<=LAST,'LATER_CLOCK')
        rows.append(quotes.point(minute,request,2,i,head['quote'],head['base_quote']))
    earliest = next((r for r in rows if not r['blockers']),None)
    protective = next((r for r in rows if not r['blockers'] and r['distance_to_protective_stop']>0 and
                       (1 if request.side=='LONG' else -1)*(r['close']-request.stop)>0),None)
    return dict(first=head,probes=rows,earliest_market=earliest,earliest_market_and_stop=protective,cutoff=cutoff)


def witnessed_quote(events, at, grants):
    """True only on a native rejection event or a retained order's documented override."""
    return next((e for e in events if AT(e['at'])==at and e['reason']==OUTSIDE and
                 e['status'] in ('REJECTED','UNFILLED')),None) or grants.get(at)


def grade(items):
    bins = defaultdict(lambda:dict(count=0,quote_rejections=0,same_clock_fills=0))
    rates = Counter()
    for x in items:
        if x['result'] not in ('QUOTE_REJECTED','SAME_CLOCK_BOTH_FILLED'):
            rates[x['result']]+=1
            continue
        flagged,positive = x['forecast']['flagged'],x['result']=='QUOTE_REJECTED'
        score = x['forecast']['score']
        if score is None:
            rates['HISTORY_UNKNOWN']+=1
            continue
        grade_ = bins[score]
        grade_['count']+=1
        grade_['quote_rejections' if positive else 'same_clock_fills']+=1
        rates['TP' if positive and flagged else 'FN' if positive else 'FP' if flagged else 'TN']+=1
    return dict(counts=dict(rates),bins=dict(bins))


def concentration(rows, rounds, market):
    wins = sorted((r for r in rows if r['one_tick_net']>ZERO),key=lambda r:(-r['one_tick_net'],r['anchor'][2]))
    losses = sorted((r for r in rows if r['one_tick_net']<ZERO),key=lambda r:(r['one_tick_net'],r['anchor'][2]))
    net = sum((r['one_tick_net'] for r in rows),ZERO)
    mature = set(market.execution.rank1_by_day.values())
    ends = {}
    for day in sorted(market.execution.rank1_by_day):
        ends[(day.year,(day.month-1)//3+1)] = str(day)
    by_contract = {c:dict(count=0,net=ZERO) for c in sorted(mature)}
    by_open = {k:dict(count=0,net=ZERO) for k in ends}
    calendar = {k:dict(net=ZERO,cash=ZERO,floating=ZERO) for k in ends.values()}
    for row in rows:
        when = row['day']
        for group in (by_contract[row['anchor'][0]],by_open[when.year,(when.month-1)//3+1]):
            group['count']+=1
            group['net']+=row['one_tick_net']
        for x in exits.legs.frag.quarter_round(rounds[row['anchor']],market,list(ends.values())):
            for k in ('cash','floating','net'):
                calendar[x['end']][k]+=x[k]
    check(all(sum((r['net'] for r in g.values()),ZERO)==net for g in (by_contract,by_open,calendar)),
          'CONCENTRATION_BRIDGE')
    def drop(x):
        return {str(n):net-sum((r['one_tick_net'] for r in x[:n]),ZERO) for n in (1,3,5)}
    def leave(groups):
        return {k:dict(v,without=net-v['net']) for k,v in groups.items()}
    return dict(count=len(rows),net=net,winning=len(wins),losing=len(losses),
                gross_winners=sum((r['one_tick_net'] for r in wins),ZERO),
                gross_losers=sum((r['one_tick_net'] for r in losses),ZERO),
                floating=sum((rounds[r['anchor']].floating for r in rows),ZERO),
                without_winners=drop(wins),without_losers=drop(losses),
                top_winners=[r['anchor'] for r in wins[:5]],top_losers=[r['anchor'] for r in losses[:5]],
                by_contract=leave(by_contract),by_entry_quarter=leave({f'{k[0]}Q{k[1]}':v for k,v in by_open.items()}),
                by_settlement_quarter=leave(calendar))


def analyze(attribution, reference_report, pressure_report, market):
    """Validate open-quote evidence against the two wire accounts and their shared execution minutes."""
    a,b = reference_report,pressure_report
    book_costs = exits.profile(a,None),exits.profile(b,None)
    check(book_costs[0][0]==book_costs[1][0] and book_costs[0][1]==1 and book_costs[1][1]==2 and
          _wire(book_costs)==[attribution['before_cost'],attribution['after_cost']],'COSTS')
    check(a['signal_decisions']==b['signal_decisions'] and a['signals']==b['signals']==
          payload_hash(a['signal_decisions']) and a['terms']==b['terms']==market.execution.sources['snapshot'] and
          max(market.execution.rank1_by_day)<=LAST,'SOURCE')
    net = D(b['settled_net'])-D(a['settled_net'])
    check(net==D(attribution['net']),'ATTRIBUTION_NET')
    decisions = {(r['contract'],r['side'],AT(r['at'])):r for r in a['signal_decisions'] if r['action'].startswith('OPEN_')}
    # Freeze all prefix features before reading any outcome receipts or probing later minutes.
    forecasts = {k:history(row,market) for k,row in decisions.items()}
    forecast_hash = payload_hash(list(forecasts.values()))
    checked = {anchor(r['anchor']):r for r in attribution['rows']}
    low,high = (exits.group_book(r,market,cost) for r,cost in zip((a,b),book_costs,strict=True))
    check(len(decisions)==len(checked)==len(attribution['rows']) and
          low['snapshot'][0].keys()==high['snapshot'][0].keys()==checked.keys(),'COHORT')
    _,_,requests = exits.f.retry.attempts(b)
    native = {key:r for key,r in quotes.rejected(b)}
    grants = defaultdict(dict)
    for g in b.get('grace',[]):
        grants[g['decision_id']][AT(g['initial']['at'])] = g
    labels, abandoned, delayed, unresolved = [],[],[],[]
    expected = {k for k,r in checked.items() if r['group']=='BASE_ONLY:OPEN_QUOTE'}
    seen = set()
    for key in decisions:
        old,new = low['rounds'].get(key),high['rounds'].get(key)
        row = checked[key]
        economics = exits.legs.frag.difference(exits.legs.frag.economics(old),exits.legs.frag.economics(new))
        check(all(D(row[k])==economics[k] for k in ('net','cash','settlement_mark')),'ATTRIBUTION_ROW')
        if old is None:
            continue
        earlier = old.legs[0]
        at = AT(earlier['fill_at'])
        known = AT(decisions[key]['confirmed_at'])
        attempt = high['snapshot'][0][key]
        identity = attempt.get('request_id')
        events = high['snapshot'][1].get(identity,())
        fragility = forecasts[key]
        item = dict(anchor=key,forecast=fragility,one_tick=earlier,high_attempt=attempt,
                    high_events=events,high_fill=new.legs[0] if new is not None else None)
        if not identity:
            labels.append(dict(item,result='HIGH_GATE_'+attempt['status']))
            continue
        order = requests[identity]
        check((order['contract'],order['side'],AT(order['confirmed_at']))==(key[0],key[1],known),'REQUEST_ID')
        same_size = order['quantity']==earlier['quantity']==fragility['quantity']
        next_at = market.candidate_after(key[0],known)
        if new is not None and AT(new.legs[0]['fill_at'])==at and at==next_at and same_size:
            labels.append(dict(item,result='SAME_CLOCK_BOTH_FILLED'))
            continue
        witness = witnessed_quote(events,at,grants.get(identity,{}))
        if witness is None or at!=next_at or not same_size:
            if key in expected:
                check(identity in native,'UNLINKED_ABANDONMENT')
                seen.add(key)
                unresolved.append(dict(item,result='NATIVE_REJECTION_NOT_SAME_COMPARABLE_CLOCK',
                                       rejected_at=native[identity].rejected_at,delta=economics))
            labels.append(dict(item,result='NOT_COMPARABLE_EXECUTION_CLOCK_OR_QUANTITY'))
            continue
        initial = market.rows[key[0],at]
        bar = initial.execution.bar
        frozen = quotes.Rejection(key[0],key[1],key[2],known,at,order['quantity'],D(order['risk_stop']),decisions[key]['source'])
        outcome = next_quotes(market,frozen,at)
        first = outcome['first']
        check(at>max(known,initial.facts_known_at) and bar.trading_day<=LAST and
              (first['base_quote'],first['base_quote_block'])==(D(earlier['price']),None),'SAME_CLOCK_QUOTE')
        point = dict(anchor=key,at=at,day=bar.trading_day,request=order,events=events,witness=witness,
                     quote=outcome,one_tick=earlier,one_tick_net=old.settled,forecast=fragility,delta=economics)
        if new is not None:
            check(AT(new.legs[0]['fill_at'])>at and new.legs[0]['decision_id']==identity,'RETRY_IDENTITY')
            delayed.append(dict(point,actual_later_fill=new.legs[0]))
            labels.append(dict(item,result='ACTUAL_QUOTE_DELAY'))
        elif identity in native and native[identity].rejected_at==at:
            check(key in expected and events[-1]['status']=='REJECTED' and economics['net']==-old.settled,'TERMINAL_ABANDONMENT')
            seen.add(key)
            abandoned.append(point)
            labels.append(dict(item,result='QUOTE_REJECTED'))
        else:
            if key in expected:
                check(identity in native and native[identity].rejected_at>at,'TERMINAL_CAUSE')
                seen.add(key)
            unresolved.append(dict(point,result='LATER_GATE_OR_TERMINAL',actual_later_fill=None))
            labels.append(dict(item,result='QUOTE_THEN_OTHER_TERMINAL'))
    check(seen==expected,'QUOTE_GROUP_COVERAGE')
    table = concentration(abandoned,low['rounds'],market)
    return _wire(dict(net=net,forecast_hash=forecast_hash,forecasts=list(forecasts.values()),
                      concentration=table,rejections=abandoned,actual_delays=delayed,other_rejections=unresolved,
                      prospective=dict(total=grade(labels),early=grade(x for x in labels if x['forecast']['day']<=EARLY_LAST),
                                       late=grade(x for x in labels if x['forecast']['day']>EARLY_LAST),records=labels),
                      future_market_only=Counter(x['quote']['earliest_market']['offset'] if x['quote']['earliest_market'] else
                                                 'NOT_WITHIN_FIVE' for x in abandoned)))


def study():
    raw = (ROOT/'docs/research/subing-adaptive-pressure72.md').read_bytes()
    head,mark,_ = raw.partition('\n## 结果\n'.encode())
    check(mark and sha256(head).hexdigest()==PLAN,'PROTOCOL')
    attr = exits.f.holding.read(exits.OUTPUT/'review',PARENT)
    check(attr['protocol']==exits.PLAN,'ATTRIBUTION_SOURCE')
    directory = ROOT/'output/subing-original-71/chain/accounts'
    a,b = (exits.f.holding.read(directory,attr[k]) for k in ('parent','new'))
    market = exits.f.retry.Market(exits.legs.h.prepare(market_only=True)[0])
    report = analyze(attr,a,b,market)
    check(report['concentration']['count']==59 and not report['actual_delays'] and not report['other_rejections'],'FROZEN_59')
    return exits.legs.base.entry.store(OUTPUT,dict(protocol=PLAN,source=PARENT,books=[attr['parent'],attr['new']],**report))


if __name__=='__main__':
    print(study())
