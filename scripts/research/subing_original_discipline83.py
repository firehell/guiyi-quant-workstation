"""Causal opening-range and P7 review. This projection never changes an account."""
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk22 as risk
from scripts.research import subing_adaptive_pause70 as pause
from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_original_discipline80 as opening

ROOT, AT, DAY = chain.ROOT, opening.AT, opening.DAY
TICK = opening.minutes70.TICK
P17 = 'P17_RANGE_EXIT_CONFIRMED'
PLAN = 'e2d616407f912b5e2575e1117fcc84f7ea6da66720e9b6f1d202d4aa8d58c1f2'
MARKET80 = '0759e986a72fe16150acba2701259896670abd9bd007642ac5c5b493d37600dd'
OUTPUT = ROOT/'output/subing-original-83/discipline'


def require(ok,why):
    if not ok:
        raise ValueError('DISCIPLINE83_'+why)


def vwap_prefix(minutes, amounts, sessions, cross, source):
    """Compute a diagnostic VWAP from exactly the trusted prefix received at the decision clock."""
    at, known = AT(cross['bar_end']),AT(cross['confirmed_at'])
    day, contract = DAY(cross['trading_day']),cross['physical_contract']
    require(bool(source) and minutes and len(minutes)==len(amounts) and at<known, 'VWAP_SOURCE')
    for row in minutes:
        bar = row.execution.bar
        require((bar.physical_contract,bar.trading_day,bar.frequency)==(contract,day,'1m') and
                row.active_rank1 and bar.observation_eligible and
                row.facts_known_at<=row.received_at==bar.bar_end<=at and
                bar.confirmed_at<=row.received_at,'VWAP_PREFIX_CLOCK')
    points = opening.minutes70.aggregate(sessions,minutes,amounts,cut=at)
    current = points[at]
    previous = list(points.values())[-2] if len(points)>1 else None
    require(current['known_at']<=known and (previous is None or previous['known_at']<at),'VWAP_AVAILABLE')
    return dict(contract=contract,day=day,end=at,known_at=current['known_at'],value=current['vwap'],
                missing_from=current['gap'],close=current['close'],previous=previous,
                source=source,last_minute_source=current['last_minute_source'])


def has_product_exposure(frame, product):
    """Use the confirmed product scope, keeping all-account daily loss independent."""
    return any(risk._product(c)==product for c,_,_ in (frame.positions or ())) or any(
        risk._product(c)==product for orders in (frame.pending_opens or (),frame.pending_exits or ()) for _,c in orders)


def review_opening(tape, cross, sessions, state, frame, *, technical_action, qualification_source=None,
                   sized=False, same_clock_change=False, vwap=None):
    """Return an auditable opening status and P7 forecast for one present opportunity.

    The account State and Frame are the trusted pre-review prefix. A returned
    recovery candidate must still go through native account review and receipt.
    """
    contract,side,frequency = (cross[k] for k in ('physical_contract','direction','frequency'))
    product, day = cross['product'],DAY(cross['trading_day'])
    at, known = AT(cross['bar_end']),AT(cross['confirmed_at'])
    require(at.utcoffset() is not None and known.utcoffset() is not None and at<known and
            (frame.day,frame.at,frame.opportunity)==(day,known,None) and risk._product(contract)==product and
            side in ('LONG','SHORT') and type(sized) is bool and type(same_clock_change) is bool,
            'REVIEW_IDENTITY')
    require(state.round_basis in (None,risk.NET) and
            (frame.limit is None or isinstance(frame.limit,risk.DayStartEquity)),'ORIGINAL_P7_BASIS')
    require(sessions and all(s.trading_day==day and s.known_at<=s.start<s.end and s.source_identity
                             for s in sessions) and all(a.end<=b.start for a,b in zip(sessions,sessions[1:])),
            'SESSION_PROOF')
    bound = tape.pair(frequency,at)
    require(bound is not None and (tape.product,tape.contract)==(product,contract) and
            (bound[1]['source'],bound[1]['trading_day'],AT(bound[1]['confirmed_at']),bound[1]['phase'])==
            (cross['source'],cross['trading_day'],known,'OWNED') and
            AT(bound[0]['confirmed_at'])<at,'CURRENT_PHYSICAL_PREFIX')
    result = opening.strict_opening(tape,cross,sessions)
    if vwap is not None:
        require((vwap['contract'],vwap['day'],vwap['end'])==(contract,day,at)
                and at<vwap['known_at']<=known and vwap['source'] and
                D(bound[1]['close'])==vwap['close'],'VWAP_DECISION_IDENTITY')
    qualified = technical_action=='OPEN_'+side
    require(not qualified or bool(qualification_source),'TECHNICAL_PROVENANCE')
    in_scope = next((s for s in sessions if s.start<at<=s.end),None)
    completion = risk.Completion(contract,frequency,at,known,in_scope,
                                 frequency=='1d' and in_scope==sessions[-1]) if in_scope else None
    current = risk._current_completion(completion,contract=contract,frequency=frequency,day=day,endpoint=at,at=known)
    exposure_known = all(obj is not None for obj in (frame.positions,frame.pending_opens,frame.pending_exits))
    occupied = same_clock_change or has_product_exposure(frame,product)
    ready = bool(qualified and result.reason==P17 and sized and exposure_known and not occupied and current
                 and state.round_basis==risk.NET)
    opportunity = risk.Opportunity(contract,day,at,known,qualification_source,True,completion) if ready else None
    predicted, outcome = risk.advance(state,replace(frame,opportunity=opportunity))
    halt_day = dict(predicted.halted_products).get(product)
    if not qualified:
        verdict = 'TECHNICAL_NOT_QUALIFIED'
    elif result.reason!=P17:
        verdict = 'WAIT_OPENING_RANGE'
    elif not exposure_known:
        verdict = 'WAIT_POSITION_OR_ORDER_EVIDENCE'
    elif occupied:
        verdict = 'OCCUPIED_OR_SAME_CLOCK'
    elif not sized:
        verdict = 'P6_NOT_ESTABLISHED'
    elif outcome.daily!='RECHECK_DAILY_RISK':
        verdict = outcome.daily
    elif not predicted.rounds_known or state.round_basis is None:
        verdict = 'WAIT_ROUND_LOSS_BASIS'
    elif outcome.recovery_product==product:
        verdict = 'P7_REVIEW_RECOVERY_OPPORTUNITY'
    elif halt_day is not None:
        verdict = 'P7_SAME_TRADING_DAY' if halt_day==day else 'P7_PAUSE_CURRENT_COMPLETION_REQUIRED'
    else:
        verdict = 'RECHECK_ORDER_PRECONDITIONS'
    product_status = 'PRODUCT_PAUSED' if halt_day is not None else outcome.product
    return dict(contract=contract,side=side,at=at,known_at=known,verdict=verdict,
                opening=asdict(result),vwap=vwap,p7=dict(asdict(outcome),halt_day=halt_day,product=product_status,
                candidate=asdict(opportunity) if verdict=='P7_REVIEW_RECOVERY_OPPORTUNITY' else None,
                current_completion=current))


def market_context(prepared):
    ex,physical,_ = prepared
    require(payload_hash({k:t.identity for k,t in physical.items()})==opening.SCOPE.PHYSICAL,'ARCHIVE')
    tapes = {k:opening.ENTRY.Tape(t.item) for k,t in physical.items()}
    raw = {(k,AT(c['bar_end'])):c for k,t in physical.items() for c in t.item['crossings']['15m']}
    windows = {(i.contract,i.sessions[0].trading_day):i.sessions for i in ex.calendar}
    return tapes,raw,windows


def answered_figures(prepared, tapes, raw, windows):
    study80 = chain.read(opening.OUTPUT,MARKET80)
    discipline69 = opening.minutes70.prior
    answers = discipline69.source_answers()
    require(answers['P17']['text']=='15 分钟' and answers['P18']['text']=='图一开多，图二等','OWNER_ANSWER')
    reference = chain.read(discipline69.OUTPUT,opening.minutes70.REFERENCE)
    ex = prepared[0]
    packets = {DAY(p['day']):p for p in ex.turnover_packets}
    cache = defaultdict(list)
    for m in ex.minutes:
        if m.active_rank1:
            cache[m.execution.bar.trading_day].append(m)
    output = []
    for number,item in enumerate(study80['p18'],1):
        detail = item['crossing']
        contract,at = detail['contract'],AT(detail['at'])
        cross = raw[contract,at]
        day = DAY(cross['trading_day'])
        sessions = windows[contract,day]
        packet = packets[day]
        opening.minutes70.signature(sessions,contract,cache[day],packet,day)
        seen = [m for m in cache[day] if m.execution.bar.bar_end<=at]
        vwap = vwap_prefix(seen,packet['amounts'][:len(seen)],sessions,cross,packet['physical'])
        actual = opening.strict_opening(tapes[contract],cross,sessions)
        require(detail['p17']==actual.reason=='P18_UNPROVEN' and actual.completed_inside==(11 if number==1 else 16)
                and vwap['value']==D(detail['vwap']) and item['answer']==('OPEN_LONG' if number==1 else 'WAIT'),
                'ANSWERED_FIGURE')
        previous = vwap['previous']
        signals = reference['p18']
        sealed, = [x for x in signals if AT(x['decision']['at'])==at]
        require(sealed['answer']==item['answer'] and previous['vwap'] is not None,'ANSWERED_PROVENANCE69')
        benchmark = (vwap['close']-vwap['value'])/vwap['value']
        price_up = vwap['close']>previous['close']
        both = (price_up and vwap['value']>previous['vwap'] and vwap['close']>vwap['value']
                and previous['close']>previous['vwap'])
        output.append(dict(figure=number,contract=contract,at=at,answer=item['answer'],
                           original_condition=actual.reason,completed_inside=actual.completed_inside,
                           offset=benchmark,vwap=vwap,hypothesis=dict(price_only=price_up,price_and_vwap=both),
                           answer_source=answers['P18']['source']))
    require(len(output)==2 and all(x['offset']<D('0.01') and x['hypothesis']['price_only']==
                                   x['hypothesis']['price_and_vwap'] for x in output),'UNDERDETERMINED_P18')
    return output


def recovery_examples(prepared, tapes, raw, windows):
    """Reuse the actual 71 ledger audit as market and funding evidence for 83 decisions."""
    execution = prepared[0]
    market = pause.s57.Market(execution)
    results = []
    expected = {pause.REVIEW:'P7_REVIEW_RECOVERY_OPPORTUNITY', 'SAME_TRADING_DAY':'P7_SAME_TRADING_DAY',
                'OUTSIDE_CURRENT_COMPLETION':'P7_PAUSE_CURRENT_COMPLETION_REQUIRED'}
    for ticks in (1,2):
        pin = chain.PINS[chain.PROBE,ticks]
        report = chain.read(chain.OUTPUT/'accounts',pin)
        chain.verify(chain.PROBE,ticks,report)
        evaluated = pause.audit(report,market,coords=(ticks,ticks))
        selected = [x for x in evaluated['paused_signals'] if x['scenario'] in expected]
        require(selected and all(not x['lots'] and not x['pending'] for x in selected),'P7_PREFIX_FLAT')
        signals = {AT(x['at']):x for x in report['signal_decisions']}
        actual_reviews = {AT(r['evidence']['known_at']):r['evidence']
                          for r in report['projections']['recoveries'] if r['allowed']}
        fills = defaultdict(list)
        for leg in report['fills']:
            fills[AT(leg['fill_at'])].append(leg)
        funding,_,_ = pause.s57.funding(report,market,fills,{AT(x['at']) for x in selected})
        for item in selected:
            at, known = AT(item['at']),AT(item['known_at'])
            contract, day = item['contract'],DAY(item['day'])
            account_id = report['run_id']
            state = risk.State(account_id,pin,counters=(('jm',risk.STREAK),),
                               halted_products=(('jm',DAY(item['pause_day'])),))
            snap = funding[at]
            require(not snap['inventory'] and not snap['lots'] and not snap['guarded'] and len(item['losses'])==risk.STREAK,
                    'P7_RECOVERY_STATE')
            limit = risk.DayStartEquity(account_id,day,snap['day_start'],snap['known_at'],pin)
            frame = risk.Frame(account_id,pin,known,day,(),(),(),D(0),snap['day_start'],snap['equity'],
                               limit=limit,rounds_complete=True)
            signal = signals[at]
            receipt = item.get('receipt')
            source = receipt['source'] if receipt else signal['evidence']
            checked = review_opening(tapes[contract],raw[contract,at],windows[contract,day],state,frame,
                                     technical_action=signal['action'],qualification_source=source,sized=True)
            require(checked['verdict']==expected[item['scenario']] and
                    (checked['p7']['candidate'] is not None)==bool(receipt),'P7_ORIGINAL_LANE')
            if receipt is not None:
                require(_wire(checked['p7']['candidate'])==actual_reviews[known] and
                        receipt['events'][0]['at']==known.isoformat(),'P7_KNOWN_REQUEST')
            results.append(dict(ticks=ticks,account=pin,signal=signal,prior=item,
                                qualification=checked))
    return results


def study(prepared=None):
    protocol = (ROOT/'docs/research/subing-original-discipline83.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(protocol).hexdigest()==PLAN,'PLAN')
    prepared = prepared or chain.h.prepare(market_only=True)
    tapes,raw,windows = market_context(prepared)
    figures = answered_figures(prepared,tapes,raw,windows)
    frozen = chain.read(opening.OUTPUT,MARKET80)
    p17 = Counter()
    returns = 0
    for row in frozen['rows']:
        contract, at, day = row['contract'],AT(row['at']),DAY(row['day'])
        finding = opening.strict_opening(tapes[contract],raw[contract,at],windows[contract,day])
        require(finding.reason==row['p17'],'P17_FULL_TAPE')
        p17[finding.reason]+=1
        if row['state']['phase']=='INSIDE_AFTER_RETURN':
            require(finding.reason==P17 and _wire(finding.first_exit_at)==row['state']['first_exit']['at'],
                    'REENTRY_P17_PERSISTS')
            returns += 1
    require(sum(p17.values())==1379 and p17[P17]==1067 and returns==356,'P17_COUNTS')
    reviews = recovery_examples(prepared,tapes,raw,windows)
    tally = {t:Counter(x['qualification']['verdict'] for x in reviews if x['ticks']==t) for t in (1,2)}
    return chain.store(OUTPUT,dict(protocol=PLAN,market=MARKET80,p17=p17,returns=returns,
                                   p18=figures,p7=tally,review_checks=reviews))


if __name__=='__main__':
    print(study(),flush=True)
