"""Audit expected and absent P7 reviews at every frozen signal clock."""
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal as D
from hashlib import sha256
from zoneinfo import ZoneInfo

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_combined68 as combined
from scripts.research import subing_adaptive_legs66 as legs
from scripts.research import subing_adaptive_streak57 as s57

AT, ZERO, TICK = s57.AT,s57.ZERO,s57.TICK
ROOT = s57.ROOT
PLAN = '4361f75b67785c911fbce0a67bc0f755e5c044f3d7d69111e55e751ca561c1fc'
OUTPUT = ROOT/'output/subing-adaptive-70/pause'
ZONE = ZoneInfo('Asia/Shanghai')
TERMINAL = s57.holding.ORDER_TERMINAL | {'SUPERSEDED'}
OCCUPIED = 'SAME_CLOCK_CHANGE_OR_OCCUPIED'
STREAK = s57.base.p7.STREAK
DAILY = s57.base.p7.DAILY
UNPROVEN = 'P7_DAY_START_OR_MARK_UNPROVEN'
REVIEW = 'REVIEW_CURRENT_OPPORTUNITY'


def check(ok, why):
    if not ok:
        raise ValueError('PAUSE70_'+why)


def gates(state, *, technical, day, completed, changed, lots, pending, guarded, funded, sized):
    """Apply the existing driver's attempt order at the pre-submission frontier."""
    if not technical:
        return 'TECHNICAL_FILTER'
    if changed or lots or pending:
        return OCCUPIED
    if not sized:
        return 'P6_NOT_ESTABLISHED'
    if guarded:
        return DAILY
    if not funded:
        return UNPROVEN
    if state.halted is None:
        return 'NOT_HALTED'
    if not state.qualifies_day(day):
        return 'SAME_TRADING_DAY'
    if not completed:
        return 'OUTSIDE_CURRENT_COMPLETION'
    return REVIEW


def frontier(events, signals, attempts):
    """Project working orders just before the current signal can submit its own."""
    stream = iter(sorted(events,key=lambda e:AT(e['at'])))
    pending, result = {}, {}
    event = next(stream,None)

    def apply(row):
        k = row['decision_id']
        if row['status']=='PENDING':
            check(k not in pending,'PENDING_DUPLICATE')
            pending[k] = row
        elif row['status'] in TERMINAL:
            pending.pop(k,None)

    for at,signal in signals.items():
        known = AT(signal['confirmed_at'])
        own = attempts.get(at,{}).get('request_id')
        downstream, recent = [], []
        while event is not None and AT(event['at'])<=known:
            point = AT(event['at'])
            if event['decision_id']==own and point==known:
                downstream.append(event)
            else:
                apply(event)
                if point in (at,known):
                    recent.append(event)
            event = next(stream,None)
        result[at] = dict(pending=tuple(sorted(pending)),at_clock=tuple(recent))
        for row in downstream:
            apply(row)
    return result


def completion(market, minute, endpoint, known):
    bar = minute.execution.bar
    options = market.sessions[bar.physical_contract,bar.trading_day]
    selected, = (s for s in options if s.start<endpoint<=s.end)
    check(selected.start==bar.session_open_at and selected.known_at<=endpoint and
          max(minute.facts_known_at,minute.received_at,bar.confirmed_at)<=known and minute.active_rank1,
          'MARKET_PREFIX')
    good = endpoint<known<=selected.end and (endpoint-selected.start)%timedelta(minutes=15)==timedelta(0)
    return selected,good


def receipt(signal, attempt, minute, offset, session, cmd, rec, subjects, bases, plans, ledger):
    at,known = AT(signal['at']),AT(signal['confirmed_at'])
    bar = minute.execution.bar
    after,index,evidence = cmd
    source = payload_hash((s57.base.entry.POLICY,signal,bar.source_identity))
    expected = dict(contract=bar.physical_contract,day=str(bar.trading_day),bar_end=signal['at'],known_at=signal['confirmed_at'],
                    source_identity=source,independently_qualified=True,
                    completion=dict(contract=bar.physical_contract,frequency='15m',expected_end=at,
                                    observed_at=known,session=asdict(session),final_session=False))
    check(after==offset and evidence==_wire(expected) and rec==dict(allowed=True,evidence=evidence),'REVIEW_WITNESS')
    check(attempt['status']=='QUEUED' and attempt.get('request_id') is not None,'REVIEW_NO_REQUEST')
    key = attempt['request_id']
    so,si,request = subjects[key]
    bo,bi,basis = bases[at]
    stored_basis, plan = plans[key]
    sign = 1 if signal['side']=='LONG' else -1
    protection = D(basis['ema'])-sign*15
    check(so==bo==after and index<bi<si and request['confirmed_at']==signal['confirmed_at'] and
          request['evidence_id']==basis['source_identity']==source and request['contract']==basis['contract']==signal['contract'] and
          request['side']==basis['side']==signal['side'] and stored_basis==basis and
          plan['status']=='P6_RISK_ESTIMATED' and plan['target_lots']==request['quantity']==attempt['planned']==4*minute.minimum_order and
          D(request['risk_stop'])==protection==D(attempt['stop'])==D(plan['formula_price']), 'REVIEW_P6_ORDER')
    events = ledger.orders[key]
    check(events and (events[0]['status'],events[0]['at'])==('PENDING',signal['confirmed_at']),'REVIEW_INTENT')
    return dict(source=source,events=events,request=key,terminal=events[-1])


def round_facts(report, market, coords, ledger):
    if coords is None and report['costs'] in s57.base.costs.PROFILES:
        return s57._round_facts(ledger,report,market)
    if coords is None:
        ticks = report.get('slippage_ticks',report.get('entry_ticks'))
        coords = ticks,report.get('exit_ticks',ticks)
    check(coords[0] in (1,2) and coords[1] in (1,2) and D(report['fee_factor'])==1,'COSTS')
    rounds = legs.audit_rounds(report,legs.f.retry.Market(market.ex),coords)
    rows, fills = [], defaultdict(list)
    projected = {row['round_id']:row for row in report['projections']['closed_rounds']}
    for item in rounds.values():
        for leg in item.legs:
            fills[AT(leg['fill_at'])].append(leg)
        if item.path.closed is not None:
            end = item.legs[-1]
            stored = projected.pop(item.path.position)
            check((stored['closed_at'],stored['trading_day'],stored['fill_ids'],D(stored['gross'])-D(stored['fees']))==
                  (end['fill_at'],end['trading_day'],[leg['fill_id'] for leg in item.legs],item.realized),'CLOSED_ROUND')
            rows.append(dict(at=AT(end['fill_at']),day=date.fromisoformat(end['trading_day']),net=item.realized,
                             contract=item.path.contract,side=item.path.side,signal=item.path.signal_at))
    check(not projected,'CLOSE_COVERAGE')
    return sorted(rows,key=lambda v:v['at']),fills


def audit(report, market, *, opening_check=None, coords=None):
    """Return serializable proof for an existing JM replay. No review is generated from future bars."""
    ledger = s57.holding.Ledger(report)
    closed,fills = round_facts(report,market,coords,ledger)
    projection = report['projections']
    cmds,subjects,bases = s57.commands(report)
    reviews = {AT(row['evidence']['known_at']):row for row in projection['recoveries']}
    check(len(reviews)==len(projection['recoveries']) and reviews.keys()==cmds.keys(),'REVIEW_INVENTORY')
    signals = {AT(r['at']):r for r in report['signal_decisions']}
    attempts = {AT(r['at']):r for r in report['attempts']}
    check(list(signals)==sorted(signals) and len(signals)==len(report['signal_decisions']) and
          report['signals']==payload_hash(report['signal_decisions']) and len(attempts)==len(report['attempts']) and
          attempts.keys()=={a for a,r in signals.items() if r['action'].startswith('OPEN_')},'SIGNAL_COVERAGE')
    funding,triggers,max_loss = s57.funding(report,market,fills,set(signals))
    working = frontier(report['order_events'],signals,attempts)
    rows,halts,actual,overlap = [],[],[],[]
    ready = iter(closed)
    close = next(ready,None)
    state = s57.Streak()

    def consume(through):
        nonlocal close,state
        while close is not None and (through is None or close['at']<=through):
            old = state
            state = state.close(close)
            if old.halted is None and state.halted is not None:
                halts.append(dict(at=close['at'],day=close['day'],losses=state.losses))
            close = next(ready,None)

    for at,signal in signals.items():
        consume(at)
        minute,offset = market.active[at]
        bar = minute.execution.bar
        known = AT(signal['confirmed_at'])
        row = attempts.get(at)
        check(known==at+TICK and at==bar.bar_end and (signal['contract'],signal['frequency'])==
              (bar.physical_contract,'15m'),'SIGNAL_CLOCK')
        session,completed = completion(market,minute,at,known)
        if row is not None:
            check(signal['action']=='OPEN_'+signal['side'] and signal['aligned'] and signal['geometry']=='NEAR' and
                  (signal['confirmed_at'],signal['contract'],signal['evidence'],signal['side'])==
                  (row['known_at'],row['contract'],row['evidence'],row['side']),'ATTEMPT_SOURCE')
            if signal['range_reason']!='P17_RANGE_EXIT_CONFIRMED':
                check(opening_check is not None and opening_check(signal,minute) is True,'OPENING_PROOF')
        fund,work = funding[at],working[at]
        changed = bool(work['at_clock'] or fills.get(at))
        sized = (row is not None and row.get('sizing') is not None and minute.minimum_order is not None and
                 row.get('planned')==4*minute.minimum_order)
        verdict = gates(state,technical=row is not None,day=bar.trading_day,completed=completed,changed=changed,
                        lots=fund['lots'],pending=work['pending'],guarded=fund['guarded'],
                        funded=fund['known_at']<=at and fund['day_start']>0,sized=sized)
        predicted = verdict==REVIEW
        check(predicted==(known in cmds),'EXPECTED_REVIEW_'+known.isoformat())
        if row is not None:
            if verdict==OCCUPIED:
                check(row['status']==OCCUPIED,'CLOCK_PRECEDENCE')
            elif verdict=='SAME_TRADING_DAY' or verdict=='OUTSIDE_CURRENT_COMPLETION':
                check(row['status']==STREAK and 'request_id' not in row,'PAUSE_BLOCK')
            elif verdict in (DAILY,UNPROVEN):
                check(row['status']==verdict,'RISK_PRECEDENCE')
            else:
                check(row['status']!=STREAK,'UNEXPLAINED_BLOCK')
        clock_legs = tuple(fills.get(at,()))
        if any(leg['action']!='OPEN' for leg in clock_legs):
            overlap.append(dict(at=at,day=bar.trading_day,contract=bar.physical_contract,side=signal['side'],
                                paused=state.halted is not None,technical=signal['action'],scenario=verdict,
                                attempt=row['status'] if row else None,lots=fund['lots'],fills=clock_legs))
        if state.halted is not None:
            stop_at = halts[-1]['at']
            filtered_open = row is None and signal.get('prior_action')=='OPEN_'+signal['side']
            filtered_clock = (filtered_open and state.qualifies_day(bar.trading_day) and completed and
                              not changed and not fund['lots'] and not work['pending'] and not fund['guarded'] and
                              fund['known_at']<=at and fund['day_start']>0)
            fact = dict(at=at,known_at=known,day=bar.trading_day,contract=bar.physical_contract,side=signal['side'],
                        pause_day=state.halted,pause_at=stop_at,losses=state.losses,session_end=session.end,
                        night=at.astimezone(ZONE).date()!=bar.trading_day,
                        same_local_date=at.astimezone(ZONE).date()==stop_at.astimezone(ZONE).date(),
                        scenario=verdict,technical=signal['action'],pre_filter_review_clock=filtered_clock,
                        prior_action=signal.get('prior_action'),attempt=row['status'] if row else None,
                        lots=fund['lots'],pending=work['pending'],events=work['at_clock'],fills=clock_legs)
            if predicted:
                proof = receipt(signal,row,minute,offset,session,cmds[known],reviews[known],subjects,bases,
                                projection['opening_plans'],ledger)
                fact['receipt'] = proof
                actual.append(fact)
                state = s57.Streak(touched=True)
            rows.append(fact)
        else:
            check(not predicted,'NOT_HALTED')
    consume(None)
    check(len(actual)==len(cmds) and projection['counters']==([['jm',len(state.losses)]] if state.touched else []) and
          projection['halted_products']==([['jm',str(state.halted)]] if state.halted else []),'FINAL_PROJECTION')
    return _wire(dict(signals=len(signals),attempts=len(attempts),closed=len(closed),halts=halts,reviews=actual,
                      paused_signals=rows,counts=Counter(x['scenario'] for x in rows),
                      exit_clock_signals=overlap,triggers=triggers,max_floating_loss=max_loss,terminal_pause=state.halted))


def study(*, restore=True):
    raw = (ROOT/'docs/research/subing-adaptive-pause70.md').read_bytes()
    head, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(head).hexdigest()==PLAN,'PLAN')
    result = s57.holding.read(combined.OUTPUT,combined.FIRST)
    check(result['protocol']==combined.PLAN,'SOURCE')
    prepared = legs.h.prepare(market_only=True)
    market = s57.Market(prepared[0])
    check(len(market.days)==783 and market.days[-1]==date(2026,3,31),'WINDOW')
    tables = {}
    for ticks,group in result['results'].items():
        for arm in ('base','stall'):
            parent = (combined.j.OUTPUT if arm=='base' else combined.OUTPUT)/'accounts'
            digest = group['accounts'][arm]['account']
            report = s57.holding.read(parent,digest)
            check((report['slippage_ticks'],D(report['fee_factor']),report['proof'] if arm=='stall' else result['proof'])==
                  (int(ticks),1,result['proof']),'ACCOUNT')
            proof = audit(report,market)
            restored = legs.frag.restore(report,prepared[0],int(ticks)) if restore else None
            tables[arm+'_'+ticks] = dict(account=digest,restored=restored,**proof)
            print(arm,ticks,len(proof['halts']),len(proof['reviews']),proof['counts'],flush=True)
    return legs.base.entry.store(OUTPUT,dict(protocol=PLAN,source=combined.FIRST,accounts=tables))


if __name__=='__main__':
    print(study())
