"""Reconstruct exposure after each verified P7 recovery on the frozen 71/72 books."""
from collections import Counter
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_directions72 as directions
from scripts.research import subing_adaptive_pause70 as pause
from scripts.research import subing_original_chain71 as chain

AT, ROOT, ZERO = pause.AT,pause.ROOT,D(0)
PLAN = '2753bec30917635e51119c7e0e1c83fc6aaf53f7bf10bb332d43833dd823cceb'
TRACE = '0191156221fb4ceb0f408d27cf859dcfa22e2cfd7e1698f1b02831eb0d75c8ba'
OUTPUT = ROOT/'output/subing-original-73/streak'


def check(ok, why):
    if not ok:
        raise ValueError('STREAK73_'+why)


def timeline(closed, reviews):
    """Event scan with independently counted cash losses and explicit review resets."""
    events = [(r['at'],'CLOSE',r) for r in closed]+[(AT(r['evidence']['known_at']),'REVIEW',r) for r in reviews]
    losses,rolling,episodes,stops,transitions = [],[],[],[],[]
    halt,last,touched = None,None,False
    for at,kind,r in sorted(events,key=lambda x:x[0]):
        check(last is None or at>last,'EVENT_CLOCK')
        last = at
        if kind=='CLOSE':
            check(halt is None,'CLOSE_WHILE_PAUSED')
            touched = True
            if r['net']<0:
                losses = [*losses,r]
                rolling = [*rolling,r]
            else:
                losses,rolling = [],[]
            if len(losses)==3:
                halt = dict(at=at,day=r['day'],losses=losses)
                stops.append(halt)
            transitions.append(dict(at=at,kind=kind,round=r,count=len(losses),rolling=len(rolling)))
        else:
            evidence = r['evidence']
            if r['allowed']:
                check(halt is not None and halt['day']<evidence['day'] and len(losses)==3,'RECOVERY_DAY')
                episodes.append(dict(at=at,pause=halt,review=evidence,rolling_before=len(rolling)))
                losses = []
                halt = None
                touched = True
            transitions.append(dict(at=at,kind=kind,allowed=r['allowed'],count=len(losses),rolling=len(rolling)))
    return dict(reviews=episodes,halts=stops,transitions=transitions,
                terminal_count=(len(losses) if touched else None),terminal_halt=halt['day'] if halt else None)


def inventory(report):
    """Rebuild round balances from actual order/fill links, including the unclosed round."""
    ledger = pause.s57.holding.Ledger(report)
    recorded = {r['round_id']:r for r in report['projections']['closed_rounds']}
    settlements = D(report['daily'][-1]['equity'])-D(report['daily'][-1]['cash'])
    closed,opened = [],[]
    hanging = 0
    for path in ledger.rounds.values():
        legs = (path.opening,*path.exits)
        fees = sum((D(x['fee']) for x in legs),ZERO)
        gross = sum((D(x['gross']) for x in legs),ZERO)
        end = legs[-1]
        real = gross-fees
        flat = path.closed is not None
        record = None
        if flat:
            r=recorded.pop(path.position)
            check((r['fill_ids'],r['closed_at'],r['trading_day'],D(r['gross']),D(r['fees']))==
                  ([x['fill_id'] for x in legs],end['fill_at'],end['trading_day'],gross,fees),'CLOSED_IDENTITY')
            record = dict(at=AT(end['fill_at']),day=end['trading_day'],contract=path.contract,side=path.side,
                          signal=path.signal_at,opened=path.entered,net=real,gross=gross,fees=fees,request=path.position)
            closed.append(record)
        else:
            hanging += 1
        opened.append(dict(request=path.position,at=path.entered,day=path.opening['trading_day'],contract=path.contract,
                           side=path.side,signal=path.signal_at,closed=record,realized=real,
                           settlement_mark=ZERO if flat else settlements,
                           remaining=0 if flat else path.quantity(AT(report['daily'][-1]['at']))))
    check(not recorded and hanging<=1 and (hanging or settlements==0) and
          sum((r['realized'] for r in opened),ZERO)==D(report['daily'][-1]['cash'])-1_000_000 and
          sum((r['realized']+r['settlement_mark'] for r in opened),ZERO)==D(report['settled_net']),'PORTFOLIO_BALANCE')
    return closed,sorted(opened,key=lambda x:x['at']),ledger


def opening_terminal(events):
    """A later roll note can reuse the original opening ID after the order filled."""
    completed = [row for row in events if row['status'] in pause.s57.holding.ORDER_TERMINAL]
    check(len(completed)<=1,'OPEN_ORDER_TERMINAL')
    return completed[0] if completed else None


def boundary_offers(attempts, opened, book, market, start, day, end=None):
    """Keep factual observations; only the first submitted signal is a fixed-prefix counterfactual."""
    offers = []
    for row in attempts:
        at = AT(row['known_at'])
        if at<=start or end is not None and at>end:
            continue
        minute,_ = market.active[AT(row['at'])]
        if str(minute.execution.bar.trading_day)!=day:
            continue
        op = opened.get(row.get('request_id'))
        events = book.orders.get(row.get('request_id'),[])
        offers.append(dict(at=at,contract=row['contract'],signal=row['at'],side=row['side'],status=row['status'],
                           request=row.get('request_id'),terminal=opening_terminal(events),
                           opened=op,source=minute.execution.bar.source_identity))
    return offers


def follow(report, market, checked):
    """Independent post-review accounting, using physical recovery evidence from pause70.audit."""
    rounds,opens,ledger = inventory(report)
    clock = timeline(rounds,report['projections']['recoveries'])
    pauses = clock['halts']
    check([(x['at'].isoformat(),x['day']) for x in pauses]==[(x['at'],x['day']) for x in checked['halts']] and
          [x['review']['known_at'] for x in clock['reviews']]==[x['known_at'] for x in checked['reviews']], 'AUDIT_BINDING')
    projection = report['projections']
    check(projection['counters']==([] if clock['terminal_count'] is None else [['jm',clock['terminal_count']]]) and
          projection['halted_products']==([] if clock['terminal_halt'] is None else [['jm',clock['terminal_halt']]]),'TERMINAL')
    by_request = {x['request']:x for x in opens}
    attempts = sorted(report['attempts'],key=lambda x:AT(x['known_at']))
    by_known = {AT(x['known_at']):x for x in attempts}
    check(len(by_known)==len(attempts),'ATTEMPT_CLOCK')
    count_after = {x['at']:x for x in clock['transitions'] if x['kind']=='CLOSE'}
    stories = []
    for ep in clock['reviews']:
        at,evidence=ep['at'],ep['review']
        indexed = by_known[at]
        req = indexed['request_id']
        order = ledger.orders[req]
        check(order and order[0]['status']=='PENDING' and AT(order[0]['at'])==at and
              (indexed['contract'],indexed['at'])==(evidence['contract'],evidence['bar_end']),'RECOVERY_REQUEST')
        next_halt = next((x for x in pauses if x['at']>at),None)
        end = next_halt['at'] if next_halt else AT(report['daily'][-1]['at'])+pause.TICK
        window = [r for r in opens if at<r['at']<=end]
        launched = by_request.get(req)
        terminal = opening_terminal(order)
        first = window[0] if window else None
        check(launched is None or first==launched,'FIRST_OPENING_ORDER')
        check((launched is not None)==(terminal is not None and terminal['status']=='FILLED') and
              (launched is None or AT(terminal['at'])==launched['at']),'LAUNCH_RECEIPT')
        if launched is None:
            if first is not None:
                check(terminal is not None and AT(terminal['at'])<first['at'],'AFTER_NO_FILL_CLOCK')
            after_miss = boundary_offers(attempts,by_request,ledger,market,AT(terminal['at']),evidence['day'],end) if terminal else []
        else:
            after_miss = []
        first_close = first['closed'] if first else None
        next_open_options, first_new_pause, first_open_count = [],None,None
        if first_close is not None:
            joint = count_after[first_close['at']]
            first_open_count = dict(native=joint['count'],rolling=joint['rolling'])
            check(joint['count']==(1 if first_close['net']<0 else 0),'FIRST_CLOSE_COUNT')
            if first_close['net']<0:
                next_open_options = boundary_offers(attempts,by_request,ledger,market,first_close['at'],first_close['day'],end)
                first_new_pause = next((x for x in next_open_options if x['request'] is not None and x['status']=='QUEUED'),None)
        stories.append(dict(ep,terminal=terminal,launch_filled=launched is not None,first=first,first_close=first_close,
                            first_close_count=first_open_count,cutoff=end,next_actual_halt=next_halt,
                            continued_after_no_fill=launched is None and first is not None,
                            same_day_after_unfilled_launch=after_miss,same_day_after_first_loss=next_open_options,
                            first_would_meet_continued_halt=first_new_pause,opened=len(window),
                            realized=sum((x['realized'] for x in window),ZERO),
                            settled=sum((x['realized']+x['settlement_mark'] for x in window),ZERO)))
    check(sum(x['opened'] for x in stories)<=len(opens),'OVERLAPPING_RECOVERY')
    return _wire(dict(halts=pauses,episodes=stories,terminal_count=clock['terminal_count'],
                      terminal_halt=clock['terminal_halt']))


def count(episodes):
    totals = Counter()
    first_net,episode_net,marked_net,first_blocked_observed_net = ZERO,ZERO,ZERO,ZERO
    for x in episodes:
        totals['recovered']+=1
        totals['same_request_filled' if x['launch_filled'] else 'same_request_no_fill']+=1
        if x['continued_after_no_fill']:
            totals['filled_later_without_review']+=1
            if x['first']['day']==x['review']['day']:
                totals['later_filled_same_day']+=1
        if x['first_close'] is not None:
            n = D(x['first_close']['net'])
            first_net += n
            totals['first_loss' if n<0 else 'first_win' if n>0 else 'first_flat']+=1
        elif x['first'] is not None:
            totals['first_still_open']+=1
        else:
            totals['no_fill_before_end']+=1
        if x['first_would_meet_continued_halt'] is not None:
            totals['first_loss_same_day_with_later_submission']+=1
            opened = x['first_would_meet_continued_halt']['opened']
            if opened is not None:
                totals['first_exposed_submission_filled']+=1
                first_blocked_observed_net += D(opened['realized'])+D(opened['settlement_mark'])
        totals['same_day_submissions_after_first_loss']+=sum(r['request'] is not None for r in x['same_day_after_first_loss'])
        for r in x['same_day_after_first_loss']:
            if r['opened'] is not None:
                same_day = r['opened']['day']==x['first_close']['day']
                totals['same_day_fills_after_first_loss' if same_day else 'later_day_fill_of_same_day_submission']+=1
        episode_net += D(x['realized'])
        marked_net += D(x['settled'])
    return dict(totals=dict(totals),first_closed_net=first_net,within_episode_cash=episode_net,within_episode_settled=marked_net,
                first_exposed_submission_observed_net=first_blocked_observed_net)


def sources():
    raw = (ROOT/'docs/research/subing-original-streak73.md').read_bytes()
    head, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(head).hexdigest()==PLAN,'PLAN')
    directions_trace = chain.read(directions.OUTPUT/'trace',TRACE)
    paired = chain.read(directions.OUTPUT,directions.PRIMARY)
    check(directions_trace['protocol']==directions.TRACE and directions_trace['primary']==directions.PRIMARY and
          paired['protocol']==directions.PLAN and paired['design']==directions.DESIGN,'SOURCE')
    rows = [(f'71_{name}_{tick}',chain.OUTPUT,pin,chain.PLAN) for (name,tick),pin in chain.PINS.items()]
    rows.extend((f'72_{name}_{tick}',directions.OUTPUT,pin,directions.PLAN)
                for (name,tick),pin in directions.PINS.items())
    rows.extend((f'72_restore_{tick}',directions.OUTPUT,diag['account'],directions.TRACE)
                for tick,diag in directions_trace['costs'].items())
    check(len(rows)==len({pin for _,_,pin,_ in rows})==11,'ACCOUNT_SCOPE')
    return rows


def study():
    source = sources()
    prepared = chain.h.prepare(market_only=True)
    market = pause.s57.Market(prepared[0])
    check(len(market.days)==783 and str(market.days[-1])=='2026-03-31','MARKET_SCOPE')
    books = {}
    for name,folder,pin,protocol in source:
        report = chain.read(folder/'accounts',pin)
        check(report['protocol']==protocol and report['terms']==prepared[0].sources['snapshot'] and
              D(report['fee_factor'])==1 and len(report['signal_decisions'])==1379 and
              [r['day'] for r in report['daily']]==list(map(str,market.days)),'INPUT_BOOK')
        checked = pause.audit(report,market)
        q = follow(report,market,checked)
        books[name] = dict(account=pin,review_audit=payload_hash(checked),**q,**count(q['episodes']))
        print(name,books[name]['totals'],flush=True)
    summary = count([r for case in books.values() for r in case['episodes']])
    return chain.store(OUTPUT,dict(protocol=PLAN,source=directions.PRIMARY,trace=TRACE,accounts=books,summary=summary))


if __name__=='__main__':
    print(study())
