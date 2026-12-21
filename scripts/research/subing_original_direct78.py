"""Audit the two direct-sixty account branches on the frozen physical JM tape."""

from bisect import bisect_right
from collections import defaultdict
from dataclasses import asdict
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256
import argparse
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk22 as p6
from guiyi_quant import subing_original_risk27 as p9
from guiyi_quant import subing_original_risk28 as p11
from guiyi_quant import subing_original_risk29 as timing
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant.subing_original.account import _quote
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_adaptive_higher77 as higher
from scripts.research import subing_original_obligations76 as proof

AT, TICK, ROOT = proof.AT, proof.TICK, proof.ROOT
FREQ = '60m'
HOUR = timedelta(hours=1)
PLAN = '531e7aa54e817b6382cac0f4d0c071c41e0d41fa1c578d8d994efffed6aeb79c'
PRIORITY_OUTPUT = ROOT/'output/subing-adaptive-78/priority'
END = AT('2026-03-31T15:00:00+08:00')


def require(ok, tag):
    if not ok:
        raise ValueError('DIRECT78_' + tag)


def minutes_by_contract(execution):
    result = defaultdict(list)
    for minute in execution.minutes:
        result[minute.execution.bar.physical_contract].append(minute)
    return result


def qualify(prepared):
    expected = higher.overlap.scope._coverage(prepared)
    _, physical, _ = prepared
    payload = proof.replay.read(higher.m.OUTPUT/'higher', higher.PIN)
    require(payload['market']==higher.m.MARKET and payload['rule']==higher.gate.PLAN
            and payload_hash({k:t.identity for k,t in physical.items()})==higher.overlap.scope.PHYSICAL, 'SOURCE')
    known = higher.m.bundle()[0]
    evidence = {}
    for item in payload['rows']:
        if not item['both_short']:
            continue
        at, contract, day = AT(item['at']), item['contract'], item['day']
        base = physical[contract]
        higher.overlap.scope._rows(base,contract,expected)
        tape = higher.gate.e.Tape(base.item)
        checks = {}
        for frequency in ('15m', FREQ):
            raw, = [c for c in base.item['crossings'][frequency] if AT(c['bar_end'])==at]
            previous, current = tape.pair(frequency,at)
            cf = cross_point((float(previous['dif']),float(previous['dea'])),float(current['dif']),float(current['dea']))
            require(cf.cross=='DEATH' and raw['direction']=='SHORT' and raw['source']==current['source']
                    and raw['confirmed_at']==item['known']==current['confirmed_at'] and raw['trading_day']==day
                    and D(raw['height']).quantize(D('0.000001'))==D(str(cf.height)).quantize(D('0.000001')), 'DEATH_CROSS')
            facts, adjacent, _range, witnesses = higher.gate.inputs(tape,raw)
            require(facts.market.slope<0,'SLOPE')
            source = tape.rows[frequency][:bisect_right(tape.ends[frequency],at)]
            scale = higher.gate.h.rank.RankTape(source,contract=contract,frequency=frequency).evaluate(raw)
            require(scale['verdict']=='NEAR' and scale['last_reference']<at,'RANK_PREFIX')
            decision = higher.gate.e.entry.evaluate_entry(facts,(),as_of=facts.market.confirmed_at,adjacent=adjacent)
            require(decision.action=='WAIT_EVIDENCE' and decision.reason==higher.gate.GEOMETRY,'ORIGINAL_UNPROVEN')
            upper = witnesses['1d' if frequency==FREQ else '30m']
            require(upper['known']<at and upper['close_minus_average']<0,'UPPER_PRICE')
            rows = [r for r in tape.days[day] if AT(r['bar_end'])<=at]
            require([AT(r['bar_end']) for r in rows]==[end for end,key in expected[contract,'15m'] if key==day and end<=at],
                    'SESSION_15M_PREFIX')
            lower, high = D(rows[0]['low']), D(rows[0]['high'])
            first_exit = next((AT(r['bar_end']) for r in rows[1:] if not lower<=D(r['close'])<=high),None)
            require(first_exit is not None and first_exit==_range.first_exit_at and _range.reason=='P17_RANGE_EXIT_CONFIRMED',
                    'P17_EVIDENCE')
            checks[frequency] = dict(source=raw['source'],ema=D(current['ema']),height=D(str(cf.height)),
                                     slope=facts.market.slope,prior=upper,known_at=facts.market.confirmed_at,
                                     p17_exit=first_exit,rank=scale)
        evidence_60 = item['evidence']
        require(checks[FREQ]['source']==item['source'] and _wire(checks[FREQ]['rank'])==evidence_60['scale']
                and _wire(checks[FREQ]['prior'])==evidence_60['prior'] and
                known[at]['source']==checks['15m']['source'] and known[at]['action']=='OPEN_SHORT','HISTORIC_QUALIFICATION')
        context = [raw for f in ('30m','1d') for raw in base.item['crossings'][f] if AT(raw['bar_end'])==at]
        require([[r['frequency'],r['direction'],r['source']] for r in context]==item['others'] and
                all(r['direction']=='SHORT' and r['confirmed_at']==item['known'] for r in context), 'SAME_CLOCK_CONTEXT')
        for raw in context:
            frequency = raw['frequency']
            require(frequency=='30m','NO_DAILY_OVERRIDE_IN_FIXED_PAIR')
            model = higher.gate.h.rank.RankTape(tape.rows[frequency],contract=contract,frequency=frequency)
            assessment = higher.overlap.entry30(tape,model,raw,[end for end,key in expected[contract,'15m'] if key==day])
            require(assessment['independent_technical_qualification'],'SAME_CLOCK_30M_SHORT')
            checks[frequency] = assessment
        evidence[contract,at] = dict(frequencies=checks,event=item,evidence_sha=payload_hash(item))
    require(len(evidence)==2,'TWO_QUALIFIED')
    return evidence


def schedule(sessions):
    ends = {}
    for window in sessions:
        start = window.start
        while start<window.end:
            end = min(start+HOUR,window.end)
            require(end not in ends and window.source_identity and window.known_at<=window.start,'SESSION')
            ends[end] = dict(start=start,end=end,length_minutes=int((end-start)/timedelta(minutes=1)),
                             day=window.trading_day,source=window.source_identity)
            start = end
    return ends


def duration_status(count, gross, owed_clear):
    if count<6:
        return 'P8_SIX_ENDS_NOT_REACHED'
    if owed_clear:
        return 'EXISTING_CLEAR_OWNS_ENDPOINT'
    return p11.SIXTY_REASON if gross<0 else 'CURRENT_GROSS_NONNEGATIVE'


def _quote_result(row, ticks):
    price, reason = _quote(row,'SHORT',True,ticks)
    bar = row.execution.bar
    return dict(at=bar.bar_end,price=price,reason=reason,low=bar.low,high=bar.high,
                market_source=bar.source_identity,tick=row.execution.facts.tick_size)


def _preexisting(ledger, run, when):
    holds = []
    for path in ledger.rounds.values():
        if not path.entered<=when or not path.quantity(when):
            continue
        basis, = [slot['command']['value'] for slot in run['ledger_commands'] if slot['command']['kind']=='Basis'
                  and slot['command']['value']['bar_end']==path.signal_at and slot['command']['value']['contract']==path.contract]
        handed = [item['approval'] for item in ledger.approvals[path.position] if AT(item['approval']['known_at'])<when+TICK]
        holds.append(dict(anchor=(path.contract,path.side,path.signal_at),opening=path.opening['fill_id'],
                          quantity=path.quantity(when),entry_frequency=basis['frequency'],
                          active_frequency=handed[-1]['to_frequency'] if handed else basis['frequency']))
    activity = [x for x in run['order_events'] if AT(x['at'])==when]
    pending = []
    for key,events in ledger.orders.items():
        admitted = [e for e in events if e['status']=='PENDING' and AT(e['at'])<when]
        if admitted and not any(e['status'] in proof.replay.ORDER_TERMINAL and AT(e['at'])<=when for e in events):
            pending.extend(admitted)
    require(len(holds)<=1 and bool(holds or activity or pending),'ACCOUNT_GATE_NOT_PROVEN')
    return dict(existing_positions=holds,same_clock_order_events=activity,prior_pending=pending)


def reconcile(path, run, ledger, minutes, physical, sessions, orders, stop, attempt):
    opening = proof.receipts.typed_fill(path.opening)
    identity = path.position
    require(not ledger.approvals[identity],'DIRECT60_NO_HANDOVER')
    manager = proof.chain.management.ManagementReplay('jm',path.contract,sessions,require_p9_handover=True)
    intent = EntryIntent(opening.decision_id,'jm',path.contract,'SHORT',AT(attempt['known_at']),FREQ,
                         AT(attempt['at']),opening.trading_day)
    manager.queue(intent)
    own = {AT(f['fill_at']):proof.receipts.typed_fill(f) for f in (path.opening,*path.exits)}
    terminal = AT(path.closed['exit']) if path.closed else END
    expected = schedule(sessions)
    chron = {row.execution.bar.bar_end:row for row in minutes if path.entered<=row.received_at<=terminal}
    proof.audit_receipts(path,orders,ledger,{(path.contract,at):m for at,m in chron.items()},run)
    full = {AT(row['command']['bar_end']):row for row in run['projections']['management_closes']
            if row['command']['position_id']==identity}
    records = defaultdict(list)
    for row in run['management']:
        at = AT(row['at'])
        if row['contract']==path.contract and opening.fill_at<=at<=(terminal if not path.closed else terminal-TICK):
            records[at].append(row)
    forward = defaultdict(tuple)
    for order in orders.values():
        if order['position_id']==identity and order['reasons']==['RANK1_CHANGED_CLOSE_OLD']:
            at = AT(order['confirmed_at'])-TICK
            forward[at] += (proof.receipts.typed_exit(order),)
    trace, tails, actual, observed = [], [], [], set()
    for at, minute in sorted(chron.items()):
        bar = minute.execution.bar
        if fill := own.get(at):
            before = manager.state.quantity
            manager.receive(fill)
            require(manager.state.quantity==(fill.quantity if fill.action=='OPEN' else before-fill.quantity), 'FILL_QUANTITY')
            if manager.state.quantity:
                period = manager.state.period
                require((period.entry_frequency,period.active_frequency,period.active_since,period.handover_evidence_id)==
                        (FREQ,FREQ,opening.fill_at,None), 'DIRECT60_BASIS')
            actual.append(dict(at=at,fill=asdict(fill),quantity_before=before,quantity_after=manager.state.quantity))
        if not manager.state.quantity:
            require(not records[at] and at not in full,'FLAT_NO_MANAGEMENT')
            continue
        for order in forward[at]:
            manager.protect(order)
        pending_clear = bool(manager.pending and manager.pending.action=='CLEAR')
        should_manage = at>opening.fill_at and at in expected and not pending_clear
        require(manager.expects(at,bar.trading_day)==should_manage and (at in full)==should_manage, 'MANAGEMENT_ENDPOINTS')
        tick_gross = (opening.price-bar.close)*manager.state.quantity*minute.execution.facts.multiplier
        if at.astimezone(timing.LOCAL).time()==timing.TAIL_CLOCK and minute.active_rank1:
            tails.append(dict(at=at,quantity=manager.state.quantity,gross=tick_gross,reason='P14_OUTSIDE_DIRECT_60M'))
        time_expected = None
        if should_manage:
            observed.add(at)
            record, = [row for row in records[at] if row['status']!='TIME_CLEAR']
            previous, mark = physical.pair(FREQ,at)
            stored, native = full[at]['command'], full[at]['obligation']
            require(minute.active_rank1 and (stored['frequency'],D(stored['close']),stored['source_identity'],AT(stored['confirmed_at']))==
                    (FREQ,bar.close,mark.source,mark.known_at) and mark.known_at==at+TICK and previous.known_at<at
                    and expected[at]['day']==mark.trading_day,'COMPLETED_PHYSICAL_ROOT')
            require((bar.close>=stop)==bool(native),'P9_PRICE_SIDE')
            if native:
                require(native['quantity']==manager.state.quantity and native['reasons']==[p9.REASON] and
                        record['status']=='ACCOUNT_CLEAR','P9_NATIVE')
                manager.protect(proof.receipts.typed_exit(native))
                technical = None
            else:
                technical = manager.completed(previous,mark,gross_floating=tick_gross)
                require(record['frequency']==FREQ and record['quantity']==manager.state.quantity and
                        (technical['status'],list(technical['reasons']),technical['handover'])==
                        (record['status'],record['reasons'],None),'TECHNICAL_TRACE')
                if technical['exit'] and technical['exit'].confirmed_at==mark.known_at:
                    require(technical['exit']==proof.receipts.typed_exit(orders[technical['exit'].intent_id]),'TECHNICAL_ORDER')
                if mark.close>mark.ema:
                    require(technical['exit'] is not None and technical['exit'].action=='CLEAR'
                            and technical['exit'].quantity==manager.state.quantity and proof.B19 in technical['exit'].reasons,
                            'STRICT_EMA')
            already = bool(manager.pending and manager.pending.action=='CLEAR')
            verdict = duration_status(manager.completed_count,tick_gross,already)
            if not native:
                require(manager.completed_count==len(trace)+1,'DIRECT_COUNT_INCLUDES_SESSION_TAIL')
                time_expected = p11.SIXTY_REASON if verdict==p11.SIXTY_REASON else None
            trace.append(dict(endpoint=expected[at],known_at=mark.known_at,physical=mark.source,
                              previous=previous.end,previous_known_at=previous.known_at,previous_high=previous.high,
                              close=mark.close,ema=mark.ema,gross=tick_gross,quantity=manager.state.quantity,
                              first_high_cross=mark.close>previous.high and not any(r['first_high_cross'] for r in trace),
                              count=manager.completed_count,technical=record,
                              technical_order=asdict(technical['exit']) if technical and technical['exit'] else None,
                              p8_p11=verdict,native_p9=native))
        timed = manager.minute_mark(minute) if minute.active_rank1 else None
        time_rows = [row for row in records[at] if row['status']=='TIME_CLEAR']
        require((timed is not None)==bool(time_rows)==(time_expected is not None),'P11_CLOCK_OR_OTHER_TIME_RULE')
        if timed:
            require(timed.reasons==(time_expected,) and timed.confirmed_at==at+TICK and
                    timed==proof.receipts.typed_exit(orders[timed.intent_id]) and list(timed.reasons)==time_rows[0]['reasons'],
                    'P11_SETTLED_OBLIGATION')
            trace[-1]['duration_order'] = asdict(timed)
    require(observed==full.keys() and len(actual)==len(own) and (manager.state.quantity>0)==(path.closed is None), 'FULL_POSITION')
    return dict(entry_frequency=FREQ,manager_from=opening.fill_at,terminal=path.closed,
                receipts=actual,roots=trace,p14_checks=tails,ending_quantity=manager.state.quantity)


def audit(prepared, eligible, pins):
    from scripts.research import subing_adaptive_priority78 as comparison

    execution, physical, _ = prepared
    market = minutes_by_contract(execution)
    grouped_sessions = defaultdict(list)
    for day in execution.calendar:
        grouped_sessions[day.contract].extend(day.sessions)
    control = higher.m.bundle()[0]
    result = []
    for ticks, pin in sorted(pins.items()):
        report = proof.replay.read(PRIORITY_OUTPUT/'accounts',pin)
        require(report['slippage_ticks']==ticks and report['protocol']==comparison.PLAN and report['terms']==execution.sources['snapshot']
                and report['management_policy']==proof.chain.management.POLICY and report['market']==higher.PIN,'ACCOUNT')
        stream = proof.replay.read(PRIORITY_OUTPUT/'signals',report['proof'])
        require(stream['rows']==report['signal_decisions'] and len(stream['rows'])==len(control)==1379,'STREAM')
        for r in stream['rows']:
            at = AT(r['at'])
            key = r['contract'],at
            original = _wire(control[at])
            if key in eligible:
                require(r==dict(original,entry_frequency=FREQ,entry_evidence=eligible[key]['evidence_sha']),'OVERRIDE_60M')
            else:
                require(r==original,'UNCHANGED_SIX_AND_REMAINDER')
        ledger = proof.replay.Ledger(report)
        orders = proof.legs.obligation(ledger,report)
        before = proof.replay.read(higher.m.OUTPUT/'accounts',higher.m.ACCOUNTS[ticks])
        states = []
        for (contract,at), market_proof in eligible.items():
            attempt, = [a for a in report['attempts'] if (a['contract'],AT(a['at']),a['side'])==(contract,at,'SHORT')]
            old, = [a for a in before['attempts'] if (a['contract'],AT(a['at']),a['side'])==(contract,at,'SHORT')]
            receipt_id = attempt.get('request_id')
            state = dict(contract=contract,target=at,attempt=attempt,reference_77_status=old['status'],orders=[],path=None)
            if not receipt_id:
                require(attempt['status']=='SAME_CLOCK_CHANGE_OR_OCCUPIED','BLOCK_REASON_OUTSIDE_FIXED_ACCOUNTS')
                state['block_evidence'] = _preexisting(ledger,report,at)
            else:
                basis, = [slot['command']['value'] for slot in report['ledger_commands'] if slot['command']['kind']=='Basis'
                          and slot['command']['value']['bar_end']==attempt['at'] and slot['command']['value']['contract']==contract]
                state['basis'] = basis
                ema = market_proof['frequencies'][FREQ]['ema']
                stop = ema + p6.OFFSET
                require((basis['frequency'],D(basis['ema']),D(attempt['stop']))==(FREQ,ema,stop),'P6_60M_INITIAL_STOP')
                events = ledger.orders[receipt_id]
                state['orders'] = events
                terminal, = [ev for ev in events if ev['status'] in proof.replay.ORDER_TERMINAL]
                first = next((r for r in market[contract] if r.active_rank1 and r.received_at>AT(attempt['known_at'])),None)
                path = ledger.rounds.get(receipt_id)
                if terminal['status'] in ('FILLED','REJECTED') and attempt['status']=='QUEUED':
                    require(first is not None and AT(terminal['at'])==first.received_at,'FIRST_EXECUTABLE_MINUTE')
                    state['first_quote'] = _quote_result(first,ticks)
                    if terminal['reason']=='SLIPPAGE_OUTSIDE_BAR':
                        require(state['first_quote']['reason']==terminal['reason'] and path is None,'OPEN_QUOTE_REJECTION')
                require((path is not None)==(terminal['status']=='FILLED'),'OPEN_RECEIPT_ONLY_AFTER_FILLED')
                if path:
                    require(first is not None and path.entered==first.received_at and path.opening['decision_id']==receipt_id,'OPEN_FEED_RECEIPT')
                    state['path'] = reconcile(path,report,ledger,market[contract],physical[contract],grouped_sessions[contract],orders,stop,attempt)
            states.append(state)
        result.append(dict(account=pin,ticks=ticks,cases=states))
    return result


def report(pins=None):
    doc = (ROOT/'docs/research/subing-original-direct78.md').read_bytes().split('\n## 结果\n'.encode(),1)[0]
    require(sha256(doc).hexdigest()==PLAN,'PROTOCOL')
    prepared = higher.m.chain.h.prepare(market_only=True)
    eligible = qualify(prepared)
    return _wire(dict(protocol=PLAN,market_higher77=higher.PIN,
                      eligibility=[dict(contract=k[0],at=k[1],**r) for k,r in sorted(eligible.items())],
                      account=[] if not pins else audit(prepared,eligible,pins)))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--one')
    parser.add_argument('--two')
    args = parser.parse_args()
    result = report({tick:pin for tick,pin in ((1,args.one),(2,args.two)) if pin})
    print(json.dumps(dict(sha256=payload_hash(result),report=result),ensure_ascii=False,sort_keys=True))
