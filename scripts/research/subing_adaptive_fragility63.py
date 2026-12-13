"""Account and event attribution of the one- versus two-tick JM joint rule."""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date
from decimal import Decimal as D
from hashlib import sha256
from itertools import groupby

from guiyi_quant.subing_original.account import MinuteBatch, ResearchPolicy, _known_bounds
from scripts.research import subing_adaptive_boundary61 as boundary
from scripts.research import subing_adaptive_drag57 as prior
from scripts.research import subing_adaptive_joint62 as joint
from scripts.research import subing_adaptive_streak57 as streak

base, history, friction, timing, w, c = joint.base, joint.history, joint.friction, joint.timing, joint.w, joint.c
AT, ZERO = joint.AT, D(0)
SOURCE = 'ef10eb6a0de005b9a901eab8648fad2053ada45e5f9c59cef799e2e8dd9ee19a'
PLAN = 'b8bc5ecc8b80bb97da7e539adecd8a85b07dff3584ed5122d710d0fa7f9a2e1f'
OUTPUT = friction.ROOT/'output/subing-adaptive-63/fragility'
SAME, CHANGE, LOSS, ADD, NONE = 'SAME_LEG_SCHEDULE','CHANGED_COMMON_PATH','ONE_TICK_ONLY','TWO_TICKS_ONLY','NO_FILL'
DIRECT = 'TWO_TICK_SAME_MINUTE_QUOTE_OUTSIDE_BAR'
COMPONENTS = ('gross','fee_effect','cash','settlement_mark','close_mark','net')


def check(ok, rule):
    if not ok:
        raise ValueError('FRAGILITY63_' + rule)


def protocol():
    raw = (friction.ROOT/'docs/research/subing-adaptive-fragility63.md').read_bytes()
    body, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(body).hexdigest()==PLAN,'PLAN')
    refs,_,_,_=joint.protocol()
    study = friction.holding.read(joint.OUTPUT,SOURCE)
    check(study['protocol']==joint.PLAN and study['equivalent'] is True and
          study['sources']==[joint.BOUNDARY,joint.BOX_VOLUME] and len(study['clocks'])==1379,'SOURCE')
    accounts = {}
    for ticks in (1,2):
        result = study['results'][str(ticks)]['accounts']['joint']
        digest = result['account']
        run = friction.holding.read(joint.OUTPUT/'accounts',digest)
        check((run['protocol'],run['parent'],run['slippage_ticks'],D(run['fee_factor']))==
              (joint.PLAN,refs[ticks][1]['run_id'],ticks,1) and len(run['attempts'])==331 and
              (D(run['settled_net']),run['ending_lots'],run['pending_orders'])==
              (D(result['net']),result['lots'],result['pending']), 'ACCOUNT_IDENTITY')
        accounts[ticks] = digest,run
    l,r = (accounts[k][1] for k in (1,2))
    check(all(l[k]==r[k] for k in ('window','signals','signal_decisions','scale','factors','terms','minute_count','arm','mode')),
          'MATCHED_SIGNALS')
    return accounts


def restore(report, execution, ticks):
    book = boundary.Account(report['run_id'],ResearchPolicy(('jm',),slippage_ticks=ticks),calendar=execution.calendar)
    events = iter(report['ledger_commands'])
    command = next(events,None)
    seen = 0
    for _,group in groupby(execution.minutes,key=lambda m:m.execution.bar.bar_end):
        batch = tuple(group)
        book.apply(MinuteBatch(batch))
        seen += len(batch)
        while command is not None and command['after']==seen:
            book.apply(base.journal._command(command['command']))
            command = next(events,None)
        check(command is None or command['after']>seen,'COMMAND_MINUTE_OFFSET')
    check(seen==report['minute_count'] and command is None and base.journal.projection(book)==report['projections'] and
          c.short._wire([asdict(x) for x in book.fills])==report['fills'] and
          c.short._wire([asdict(x) for x in book.order_events])==report['order_events'], 'LEDGER_RESTORE')
    return dict(minutes=seen,commands=len(report['ledger_commands']),fills=len(report['fills']),order_events=len(report['order_events']))


def recognize_risk(report, rounds):
    records = {row['round_id']:row for row in report['projections']['closed_rounds']}
    changes, halt, track = [], [], []
    for path in rounds.values():
        if path.path.closed:
            row = records.pop(path.path.position)
            leg = path.legs[-1]
            gross = sum((D(x['gross']) for x in path.legs),ZERO)
            fees = sum((D(x['fee']) for x in path.legs),ZERO)
            check((row['closed_at'],D(row['gross']),D(row['fees']),row['fill_ids'])==
                  (leg['fill_at'],gross,fees,[x['fill_id'] for x in path.legs]), 'P7_CLOSED_ROUND')
            info = dict(at=AT(leg['fill_at']),day=date.fromisoformat(leg['trading_day']),contract=path.path.contract,
                        side=path.path.side,signal=path.path.signal_at,net=path.realized,position=path.path.position)
            changes.append((info['at'],'CLOSE',info))
    check(not records,'P7_ROUND_COVERAGE')
    for rec in report['projections']['recoveries']:
        changes.append((AT(rec['evidence']['known_at']),'REVIEW',rec))
    model = streak.Streak()
    for at,label,event in sorted(changes,key=lambda x:x[0]):
        check(not track or at>track[-1][0],'P7_EVENT_ORDER')
        if label=='CLOSE':
            new = model.close(event)
            if model.halted is None and new.halted is not None:
                halt.append(dict(at=at,day=new.halted,losses=new.losses))
            model = new
        elif event['allowed']:
            check(model.qualifies_day(date.fromisoformat(event['evidence']['day'])),'P7_RECOVERY_DAY')
            model = streak.Streak(touched=True)
        track.append((at,model))
    check(report['projections']['counters']==([['jm',len(model.losses)]] if model.touched else []) and
          report['projections']['halted_products']==([['jm',str(model.halted)]] if model.halted else []),'P7_TERMINAL')
    clocks = [at for at,_ in track]
    blocked = {}
    for attempt in report['attempts']:
        at = AT(attempt['known_at'])
        i = bisect_right(clocks,at)-1
        visible = track[i][1] if i>=0 else streak.Streak()
        if attempt['status']==base.p7.STREAK:
            check(visible.halted is not None and len(visible.losses)==3 and not attempt.get('request_id'),'P7_BLOCK')
            blocked[friction.attempt_key(attempt)] = dict(halted_day=visible.halted,losses=visible.losses,known_at=at)
        elif attempt['status']=='QUEUED':
            check(visible.halted is None,'P7_OPEN_DURING_HALT')
    return dict(blocked=blocked,halts=halt,recoveries=report['projections']['recoveries'],
                daily_triggers=report['projections']['day_loss_triggers'])


def quote_at(row, anchor, wanted):
    check(row is not None and row.active_rank1 and wanted>0,'OPEN_QUOTE_MARKET')
    bar,terms = row.execution.bar,row.execution.facts
    checked = friction.reduced_quote(row,anchor[1],True,1,2)
    return dict(**checked,minute_close=bar.close,volume=bar.volume,min_order=row.minimum_order,
                max_order=row.maximum_order,quantity=wanted,limit_down=terms.limit_down,limit_up=terms.limit_up,
                term_source=terms.source_id,known_at=row.facts_known_at,trading_day=bar.trading_day,
                volume_or_bounds_issue=_known_bounds(row,wanted) or ('INSUFFICIENT_VOLUME' if bar.volume<wanted else None))


def entry_state(anchor, rounds, journal, market, ticks, risk):
    attempts, events, subjects = journal
    wire_key = anchor[0],anchor[1],anchor[2].isoformat()
    attempt = attempts[wire_key]
    key = attempt.get('request_id')
    entry = timing.state(anchor,({anchor:attempt},events),rounds.get(anchor),market,ticks)
    observed = dict(entry,order_status=attempt['status'],order_events=events.get(key,()),
                    request=subjects.get(key),p7=risk['blocked'].get(anchor))
    if entry['quote'] is not None:
        target = market.rows[anchor[0],entry['at']]
        check(key in subjects and AT(subjects[key]['confirmed_at'])<entry['at'] and
              entry['at']>target.facts_known_at,'OPEN_QUOTE_TIME')
        observed['quote'] = quote_at(target,anchor,subjects[key]['quantity'])
    elif observed['status']=='SLIPPAGE_OUTSIDE_BAR':
        raise ValueError('FRAGILITY63_UNRECONCILED_QUOTE')
    return observed


def classify(old, new, original, pressure):
    if old and new:
        return (SAME if old.shape==new.shape and bool(old.path.closed)==bool(new.path.closed) else CHANGE), None
    if not old and not new:
        return NONE,None
    if new:
        return ADD,original['status']
    quote = pressure['quote']
    if (pressure['status']=='SLIPPAGE_OUTSIDE_BAR' and pressure['at']==original['at'] and quote and
            quote['prior_issue'] is None and quote['issue']=='SLIPPAGE_OUTSIDE_BAR' and
            quote['quantity']==original['quantity'] and quote['volume_or_bounds_issue'] is None):
        return LOSS,DIRECT
    return LOSS,pressure['status']


def economics(round_):
    if round_ is None:
        return dict(gross=ZERO,fees=ZERO,cash=ZERO,settlement_mark=ZERO,close_mark=ZERO,net=ZERO)
    gross, fees = (sum((D(x[k]) for x in round_.legs),ZERO) for k in ('gross','fee'))
    return dict(gross=gross,fees=fees,cash=round_.realized,settlement_mark=round_.floating,
                close_mark=round_.close_floating,net=round_.settled)


def difference(before, after):
    gross = after['gross']-before['gross']
    fees = before['fees']-after['fees']
    cash = after['cash']-before['cash']
    floating = after['settlement_mark']-before['settlement_mark']
    close = after['close_mark']-before['close_mark']
    net = after['net']-before['net']
    check(gross+fees==cash and cash+floating==net,'MARK_BRIDGE')
    return dict(gross=gross,fee_effect=fees,cash=cash,settlement_mark=floating,close_mark=close,net=net)


def direct_same(old, new, market):
    price, fee_effect = ZERO,ZERO
    records = []
    for a,b in zip(old.legs,new.legs,strict=True):
        row = market.rows[a['contract'],AT(a['fill_at'])]
        bar,terms = row.execution.bar,row.execution.facts
        check((a['contract'],a['side'],a['fill_at'],a['fee_kind'],a['trading_day'],a['action'],a['quantity'])==
              (b['contract'],b['side'],b['fill_at'],b['fee_kind'],b['trading_day'],b['action'],b['quantity']), 'COMMON_LEG')
        slippage = prior.price_cash_effect(a['side'],a['action']=='OPEN',a['quantity'],terms.multiplier,D(b['price']),D(a['price']))
        fee = D(a['fee'])-D(b['fee'])
        check(slippage==-terms.tick_size*terms.multiplier*a['quantity'],'ONE_ADVERSE_TICK')
        price+=slippage
        fee_effect+=fee
        records.append(dict(at=bar.bar_end,source=bar.source_identity,fee_source=terms.fees.source_id,
                            tick=terms.tick_size,price_effect=slippage,fee_notional_effect=fee))
    return dict(price_total=price,fee_notional_total=fee_effect,legs=records)


def quarter_round(path, market, ends):
    cash = floating = ZERO
    result = []
    for stamp in ends:
        day = date.fromisoformat(stamp)
        legs = [leg for leg in path.legs if leg['trading_day']<=stamp] if path else []
        next_cash = sum((D(leg['gross'])-D(leg['fee']) for leg in legs),ZERO)
        next_floating = ZERO
        if legs:
            opening = legs[0]
            residual = opening['quantity']-sum(leg['quantity'] for leg in legs[1:])
            check(residual>=0 and opening['action']=='OPEN','QUARTER_ROUND_INVENTORY')
            if residual:
                contract = opening['contract']
                check(market.execution.rank1_by_day[day]==contract,'QUARTER_OLD_LEG')
                price = market.execution.physical_settlement[contract,day]
                moment = max(end for (name,d,_),end in market.sessions.items() if (name,d)==(contract,day))
                mult = market.rows[contract,moment].execution.facts.multiplier
                sign = 1 if opening['side']=='LONG' else -1
                next_floating = sign*residual*mult*(price-D(opening['price']))
        cash_change,mark_change = next_cash-cash,next_floating-floating
        result.append(dict(end=stamp,cash=cash_change,floating=mark_change,net=cash_change+mark_change))
        cash,floating = next_cash,next_floating
    check(not path or (cash,floating)==(path.realized,path.floating),'QUARTER_ROUND_TERMINAL')
    return result


def exit_trace(path, ledger, manager, events):
    if path is None:
        return []
    history = []
    for leg in path.legs[1:]:
        identity = leg['decision_id']
        order = ledger.exits.get(identity) or manager.get(identity)
        submitted, = (ev for ev in events[identity] if ev['status']=='PENDING')
        check(AT(submitted['at'])<AT(leg['fill_at']),'EXIT_ORDER_CLOCK')
        history.append(dict(fill_id=leg['fill_id'],order=identity,at=AT(leg['fill_at']),
                            origin='LEDGER_OBLIGATION' if order else 'NATIVE_PENDING_RECEIPT',
                            reasons=order['reasons'] if order else [submitted['reason']],
                            order_events=events[identity]))
    return history


def case_rows(books, market, ends):
    journals = {k:friction.retry.attempts(v['report']) for k,v in books.items()}
    a,b = (journals[k][0] for k in (1,2))
    check(len(a)==len(b)==331 and a.keys()==b.keys(),'PAIRED_ATTEMPTS')
    exits = {k:timing.exit_quotes(v['report'],v['rounds'],market,k) for k,v in books.items()}
    ledgers = {k:friction.holding.Ledger(v['report']) for k,v in books.items()}
    manager = {k:{r['obligation']['intent_id']:r['obligation'] for r in v['report']['projections']['management_closes']
                  if r['obligation']} for k,v in books.items()}
    exit_by_signal = defaultdict(list)
    for ticks,items in exits.items():
        for record in items:
            exit_by_signal[record['anchor'],ticks].append(record)
    rows = []
    for contract,side,stamp in sorted(a,key=lambda k:k[2]):
        anchor = contract,side,AT(stamp)
        old,new = (books[k]['rounds'].get(anchor) for k in (1,2))
        left,right = (entry_state(anchor,books[k]['rounds'],journals[k],market,k,books[k]['risk']) for k in (1,2))
        group, reason = classify(old,new,left,right)
        before,after = economics(old),economics(new)
        attribution = difference(before,after)
        common = direct_same(old,new,market) if group==SAME else None
        if common:
            check(common['price_total']+common['fee_notional_total']==attribution['net'] and
                  common['fee_notional_total']==attribution['fee_effect'], 'PURE_PRICE_FEE')
        q0,q1 = (quarter_round(path,market,ends) for path in (old,new))
        qdelta = [dict(end=p['end'],before=p['net'],after=q['net'],cash=q['cash']-p['cash'],
                       floating=q['floating']-p['floating'],net=q['net']-p['net']) for p,q in zip(q0,q1,strict=True)]
        check(sum(q['net'] for q in qdelta)==attribution['net'] and
              sum(q['cash'] for q in qdelta)==attribution['cash'],'QUARTER_BRIDGE')
        start = market.rows[contract,anchor[2]].execution.bar.trading_day
        quarter = f'{start.year}Q{(start.month-1)//3+1}'
        left_exits = exit_trace(old,ledgers[1],manager[1],journals[1][1])
        right_exits = exit_trace(new,ledgers[2],manager[2],journals[2][1])
        rows.append(dict(anchor=anchor,signal_day=start,signal_quarter=quarter,group=group,mechanism=reason,
                         before=dict(state=left,legs=old.legs if old else (),exits=left_exits,exit_quotes=exit_by_signal[anchor,1],**before),
                         after=dict(state=right,legs=new.legs if new else (),exits=right_exits,exit_quotes=exit_by_signal[anchor,2],**after),
                         direct=common,by_quarter=qdelta,delta=attribution))
    return rows,exits


def aggregates(rows, by):
    groups = defaultdict(list)
    for row in rows:
        groups[by(row)].append(row)
    result = {}
    for name,items in groups.items():
        before,after = (sum((r[side]['net'] for r in items),ZERO) for side in ('before','after'))
        closed_before,closed_after = (sum(r[side]['state'].get('closed',False) for r in items) for side in ('before','after'))
        result[name] = dict(signal_count=len(items),round_classes=Counter(r['group'] for r in items),
                            before=before,after=after,closed_before=closed_before,closed_after=closed_after,
                            winner_before=sum((max(r['before']['net'],ZERO) for r in items),ZERO),
                            loser_before=sum((min(r['before']['net'],ZERO) for r in items),ZERO),
                            delta={k:sum((r['delta'][k] for r in items),ZERO) for k in COMPONENTS})
    return dict(sorted(result.items()))


def calendar_attribution(rows, metrics, ends):
    result = {}
    for i,stamp in enumerate(ends):
        q = [r['by_quarter'][i] for r in rows]
        left,right = (m['quarters'][i] for m in metrics)
        before,after = (sum((r[k] for r in q),ZERO) for k in ('before','after'))
        post = sum((r['net'] for r in q),ZERO)
        check((before,after,post)==(left['net'],right['net'],right['net']-left['net']) and stamp==left['end']==right['end'],
              'ACTUAL_QUARTER_VALUATION')
        details = defaultdict(lambda:ZERO)
        for row,witness in zip(rows,q,strict=True):
            if witness['net']:
                details[row['group']] += witness['net']
        result[stamp] = dict(before=before,after=after,net=post,by_path=dict(details),
                             cash=sum((r['cash'] for r in q),ZERO),mark=sum((r['floating'] for r in q),ZERO))
    return result


def concentration(rows, metrics):
    by_id = {}
    for name,total in zip(('before','after'),metrics,strict=True):
        winners = sorted((r for r in rows if r[name]['state'].get('closed') and r[name]['net']>0),
                         key=lambda r:(-r[name]['net'],r['anchor']))[:2]
        leaders = [dict(anchor=r['anchor'],net=r[name]['net'],before=r['before']['state'],after=r['after']['state']) for r in winners]
        check(len(leaders)==2,'WINNER_COVERAGE')
        largest,*_ = leaders
        by_id[name] = dict(leaders=leaders,without_largest=total['net']-largest['net'],
                           without_top_two=total['net']-sum(r['net'] for r in leaders))
    return by_id


def study():
    accounts = protocol()
    prepared = history.prepare()
    execution = prepared[0]
    market = friction.retry.Market(execution)
    risk_market = streak.Market(execution)
    proof = joint.read_clock(joint.geometry(accounts[1][1]),market)
    check(all(r['same']==r['prior_rule'] for r in proof.values()),'BOUNDARY_IDENTITY')
    books = {}
    for ticks,(digest,report) in accounts.items():
        joint.verify_report(report,report,report['signal_decisions'],market)
        ledger = restore(report,execution,ticks)
        rounds = friction.audit_rounds(report,market,D(1),ticks)
        risk = recognize_risk(report,rounds)
        fills = defaultdict(list)
        for leg in report['fills']:
            fills[AT(leg['fill_at'])].append(leg)
        _,daily,peak = streak.funding(report,risk_market,fills,set())
        check(len(daily)==len(risk['daily_triggers']),'DAY_RISK')
        book = dict(account=digest,report=report,rounds=rounds,risk=risk,ledger=ledger,peak_unrealized_loss=peak,
                    latest=timing.metrics(report,execution,market))
        books[ticks]=book
        print('reconciled',ticks,digest,book['latest']['net'],flush=True)
    metrics = [b['latest'] for b in books.values()]
    ends = [q['end'] for q in metrics[0]['quarters']]
    rows, exits = case_rows(books,market,ends)
    actual = calendar_attribution(rows,metrics,ends)
    paths = aggregates(rows,lambda r:r['group'])
    contracts = aggregates(rows,lambda r:r['anchor'][0])
    directions = aggregates(rows,lambda r:r['anchor'][1])
    signal_quarters = aggregates(rows,lambda r:r['signal_quarter'])
    mechanisms = aggregates(rows,lambda r:':'.join((r['group'],r['mechanism'] or r['group'])))
    observed = sum((r['delta']['net'] for r in rows),ZERO)
    check(observed==metrics[1]['net']-metrics[0]['net'] and sum(q['net'] for q in actual.values())==observed and
          sum(r['delta']['cash'] for r in rows)==metrics[1]['realized']-metrics[0]['realized'] and
          sum(r['delta']['settlement_mark'] for r in rows)==metrics[1]['floating']-metrics[0]['floating'] and
          sum(r['delta']['cash']+r['delta']['close_mark'] for r in rows)==metrics[1]['close']-metrics[0]['close'], 'FULL_BRIDGE')
    witnesses = [r for r in exits[2] if r['quote']['prior_issue'] is None]
    paired = {r['anchor'] for r in rows if r['group'] in (SAME,CHANGE)}
    common = {exit['anchor'] for exit in witnesses if exit['anchor'] in paired}
    common_quote_net = sum((r['delta']['net'] for r in rows if r['anchor'] in common),ZERO)
    direct_values = dict(price=sum((r['direct']['price_total'] for r in rows if r['direct']),ZERO),
                         fee=sum((r['direct']['fee_notional_total'] for r in rows if r['direct']),ZERO))
    stats = {k:dict(account=v['account'],ledger=v['ledger'],risk=v['risk'],peak_unrealized_loss=v['peak_unrealized_loss'],
                    **v['latest']) for k,v in books.items()}
    return base.entry.store(OUTPUT,dict(protocol=PLAN,source=SOURCE,books=stats,delta=observed,paths=paths,
                                        by_direction=directions,by_contract=contracts,by_entry_quarter=signal_quarters,
                                        by_economic_quarter=actual,mechanisms=mechanisms,concentration=concentration(rows,metrics),
                                        exit_evidence=dict(witnesses=witnesses,rounds=len(common),common_net=common_quote_net,
                                                           native_counts={k:len(x) for k,x in exits.items()}),
                                        common_price_fee=direct_values,rounds=rows))


if __name__=='__main__':
    print(study())
