"""Trace first technical waiting causes through the frozen 71 fills."""
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire
from guiyi_quant.subing_original.account import Fill
from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_adaptive_history60 as history
from scripts.research import subing_adaptive_holding53 as archive
from scripts.research import subing_original_management71 as management

ROOT = management.physical.ROOT
OUTPUT = ROOT / 'output/subing-original-72/receipts'
SOURCE = ROOT / 'output/subing-original-71/chain/accounts'
ACCOUNTS = {
    1:'3e15ced2ee8275303e05d2360de687b6fd144c608392d6ba317651f1590ead67',
    2:'50378589205804c02c52537d02ed6cc99ae02e2fe0743f2f462352522c69a6ea',
}
PLAN = '14bade905ecc85294f2cecb0ea393473e34e23bc81eb83762ed190fb9409ba0c'
AT = datetime.fromisoformat
TICK = management.physical.management_clock.TICK
FIRST = 'S1_FIRST_REDUCTION_CONTEXT_OR_SIZE_UNCONFIRMED'
EARLIER = 'S1_EARLIER_PREVIOUS_HIGH_ACTION_UNRESOLVED'
LOW = 'ACTIVE_BASIS_PREVIOUS_LOW_UNCONFIRMED'
S1_FILL = 'S1_FIRST_CLOSE_ABOVE_PREVIOUS_HIGH'
KEEP_ONE = 'S1_SECOND_PREVIOUS_HIGH_KEEP_ONE'
TARGET = frozenset((FIRST,EARLIER,LOW))


def require(ok, note):
    if not ok:
        raise ValueError('RECEIPTS72_' + note)


def typed_fill(row):
    data = {k:D(row[k]) for k in ('price','fee','gross')}
    data.update(trading_day=date.fromisoformat(row['trading_day']),
                bar_end=AT(row['bar_end']),fill_at=AT(row['fill_at']))
    return Fill(**(row | data))


def typed_exit(row):
    return ExitObligation(**(row | dict(confirmed_at=AT(row['confirmed_at']),
                                       reasons=tuple(row['reasons']),evidence_ids=tuple(row['evidence_ids']))))


def eligible(row):
    return (row['status']=='WAIT_EVIDENCE' and not row.get('handover') and
            not TARGET.isdisjoint(row['reasons']))


def diagnose_first(state, reductions, basis):
    earlier = [x for x in reductions if AT(x['at'])<basis]
    if state.position.decision.quantity == 1 and any(KEEP_ONE in x['reasons'] for x in earlier):
        return 'HANDED_OVER_FINAL_LOT_EMA_ONLY'
    if any(S1_FILL in x['reasons'] for x in earlier):
        return 'S1_FIRST_FILLED_UNDER_PREVIOUS_BASIS'
    if any(S1_FILL not in x['reasons'] for x in reductions):
        return 'NON_S1_REDUCTION_FIRST'
    if state.position.decision.exit_state.pending:
        return 'EXISTING_ORDER_UNSETTLED'
    if state.unresolved_structure:
        return 'EARLIER_STRUCTURE_UNRECONCILED'
    return 'UNRESOLVED_OTHER_CONTEXT'


def short_root_category(state, reasons, reductions):
    held = state.position.decision
    if FIRST in reasons:
        return diagnose_first(state,reductions,state.basis[3])
    if held.quantity==1 and sum(x['quantity'] for x in reductions)==state.opened_quantity-1:
        return 'RECEIPTED_FINAL_LOT_EMA_ONLY'
    if 'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED' in reasons:
        return 'S1_SECOND_NO_CONFIRMED_PULLBACK'
    if 'S1_FIRST_REDUCTION_NOT_SETTLED' in reasons:
        return 'S1_SECOND_RECEIPT_OR_STRUCTURE_UNPROVEN'
    if 'S1_SECOND_HIGH_REMAINING_SIZE_UNCONFIRMED' in reasons and any(
            x['basis_since']==state.basis[3] and S1_FILL not in x['reasons'] for x in reductions):
        return 'S1_SECOND_AFTER_NON_S1_REDUCTION'
    return 'S1_OTHER_UNRESOLVED'


def target_data(shadow, row, prior, bar, reductions, orders, main, previous_state):
    active = previous_state.period
    result = dict(at=bar.end, known=bar.known_at, contract=bar.contract, frequency=bar.frequency,
                  basis_since=active.active_since, quantity=previous_state.quantity,
                  close=bar.close, previous_low=prior.low, previous_high=prior.high, ema=bar.ema,
                  previous_end=prior.end, source=bar.source, previous_source=prior.source,
                  reasons=row['reasons'],has_exit=main['exit'] is not None)
    if LOW in row['reasons']:
        require(shadow.cursor is None and bar.frequency=='60m' and bar.close<prior.low and bar.close>=bar.ema
                and main['exit'] is None,'LONG_60M')
        return dict(result,category='LONG_60M_PREVIOUS_LOW_QUANTITY_UNCONFIRMED')
    scope = shadow.cursor
    require(scope and (scope.basis[2],scope.basis[3])==(bar.frequency,active.active_since),'SHORT_BASIS')
    witnessed = tuple(scope.first_high_fills)
    first_ref = scope.first_high_intent
    credited = tuple(x['id'] for x in reductions if x['intent']==first_ref)
    require(witnessed==credited and set(witnessed)<=shadow.state.fill_ids,'S1_RECEIPT_CONSUMPTION')
    return dict(result,first_receipts=witnessed,first_intent=first_ref,
                first_order=orders.get(first_ref),strictly_above_high=bar.close>prior.high,
                prior_reductions=list(reductions))


def replay_position(run, legs, marks, market, tape, sessions, points):
    opening = legs[0]
    signal = next(x for x in run['attempts'] if x.get('request_id')==opening.decision_id)
    manager = management.ManagementReplay('jm',opening.contract,sessions,require_p9_handover=True)
    manager.queue(management.physical.EntryIntent(opening.decision_id,'jm',opening.contract,opening.side,
                  AT(signal['known_at']), '15m',AT(signal['at']),opening.trading_day))
    own = {x.fill_at:x for x in legs}
    reductions, waits, roots = [], [], {}
    roots60 = {}
    orders, automatic, ledger_closes, ledger_handovers = points
    for minute in market:
        bar = minute.execution.bar
        at = bar.bar_end
        if fill := own.get(at):
            before = manager.state.quantity
            manager.receive(fill)
            require(manager.state.quantity==(fill.quantity if fill.action=='OPEN' else before-fill.quantity),
                    'FILL_QUANTITY')
            if fill.action=='REDUCE':
                order = orders[fill.decision_id]
                reductions.append(dict(at=fill.fill_at.isoformat(),intent=fill.decision_id,id=fill.fill_id,
                                       quantity=fill.quantity,reasons=order['reasons'],known=order['confirmed_at'],
                                       frequency=manager.state.period.active_frequency,
                                       basis_since=manager.state.period.active_since))
        if not manager.state.quantity:
            require(not marks.get(at),'FLAT_MARK')
            continue
        for obligation in automatic.get(at,()):
            manager.protect(obligation)
        rows = marks.get(at,())
        technical = next((row for row in rows if row['status']!='TIME_CLEAR'),None)
        if technical:
            require(manager.expects(at,bar.trading_day) and minute.active_rank1,'MANAGER_CLOCK')
            freq = manager.state.period.active_frequency
            prior, current = tape.pair(freq,at)
            stored = ledger_closes[opening.decision_id,at]
            require(current.close==bar.close and prior.known_at<at and current.known_at==at+TICK and
                    (stored['contract'],stored['frequency'],AT(stored['confirmed_at']),D(stored['close']),
                     stored['source_identity'])==(bar.physical_contract,freq,current.known_at,current.close,
                                                   current.source) and technical['frequency']==freq,'PHYSICAL_PAIR')
            if technical['status']=='ACCOUNT_CLEAR':
                require(manager.pending is not None and manager.pending.action=='CLEAR' and
                        manager.pending.reasons==tuple(technical['reasons']),'ACCOUNT_PROTECTION')
            else:
                basis, old = manager.state, manager.cursor
                require(technical['quantity']==basis.quantity,'POSITION_QUANTITY')
                target = tape.upper(freq,at,opening.side)
                gross = (bar.close-opening.price)*basis.quantity*minute.execution.facts.multiplier
                if opening.side=='SHORT':
                    gross = -gross
                main = manager.completed(prior,current,gross_floating=gross,upper=target)
                require(main['status']==technical['status'] and list(main['reasons'])==technical['reasons']
                        and _wire(asdict(main['handover']) if main['handover'] else None)==technical.get('handover'),
                        'TRACE_MATCH')
                if handover := main['handover']:
                    recorded = ledger_handovers[opening.decision_id,current.known_at]
                    require(target is not None and _wire(asdict(target))==recorded['target']
                            and recorded['approval']['to_frequency']==handover.active_frequency
                            and target.confirmed_at<at,'HANDOVER_LEDGER')
                if main['exit'] and main['exit'].confirmed_at==current.known_at:
                    require(main['exit']==typed_exit(orders[main['exit'].intent_id]),'NEW_EXIT')
                if old and not old.unresolved_high_protection and manager.cursor.unresolved_high_protection:
                    key = old.basis[3]
                    category = short_root_category(old,main['reasons'],reductions)
                    require(key not in roots and not main['handover'],'SHORT_ROOT')
                    roots[key] = dict(at=at,known=current.known_at,category=category,reasons=main['reasons'],
                                      basis_since=key,frequency=freq,quantity=basis.quantity,
                                      previous_high=prior.high,close=current.close,ema=current.ema,
                                      previous_source=prior.source,source=current.source,
                                      first_intent=old.first_high_intent,first_receipts=old.first_high_fills,
                                      pending=basis.exit_state.pending.intent_id if basis.exit_state.pending else None,
                                      structure_open=len(old.unresolved_structure),reductions=list(reductions))
                if eligible(technical):
                    witness = target_data(manager,technical,prior,current,reductions,orders,main,basis)
                    key = basis.period.active_since
                    if LOW in technical['reasons']:
                        roots60.setdefault(key,at)
                        witness['root'], witness['episode_category'] = roots60[key],witness['category']
                    else:
                        require(key in roots,'MISSING_SHORT_ROOT')
                        witness['root'], witness['episode_category'] = roots[key]['at'],roots[key]['category']
                    waits.append(witness)
        if minute.active_rank1:
            timed = manager.minute_mark(minute)
            expected = next((row for row in rows if row['status']=='TIME_CLEAR'),None)
            require((timed is None)==(expected is None),'TIME_TRACE')
            if timed:
                require(timed==typed_exit(orders[timed.intent_id]) and list(timed.reasons)==expected['reasons'],
                        'TIME_ORDER')
    return dict(position=opening.decision_id,contract=opening.contract,side=opening.side,open_at=opening.fill_at,
                open_quantity=opening.quantity,remaining=manager.state.quantity,
                final_fill=legs[-1].fill_at,exit_action=legs[-1].action,
                final_order=orders.get(legs[-1].decision_id), roots=list(roots.values()),waits=waits)


def audit(prepared, run, ticks):
    execution, physical, _ = prepared
    require(run['arm']=='candidate_rank59' and run['slippage_ticks']==ticks and
            run['management_policy']==management.POLICY and run['terms']==execution.sources['snapshot'],
            'SOURCE_IDENTITY')
    fills = {x['fill_id']:typed_fill(x) for x in run['fills']}
    # Closed and terminal open positions are indexed by the same opening receipt.
    paths = [tuple(fills[k] for k in row['legs']) for row in run['closed']]
    open_ids = {x['position_id'] for x in run['positions']}
    open_rounds = run['projections']['open_round_fills']
    for value in open_rounds.values():
        legs = tuple(fills[x] for x in value)
        require(legs[0].decision_id in open_ids,'OPEN_END')
        paths.append(legs)
    managed = defaultdict(list)
    for row in run['management']:
        managed[row['contract']].append((AT(row['at']),row))
    orders, ledger_handovers, ledger_closes = {}, {}, {}
    forward_protection, all_minutes = defaultdict(list),defaultdict(list)
    for slot in run['ledger_commands']:
        command = slot['command']
        if command['kind']=='SubmitExit':
            row = command['value']['obligation']
            orders[row['intent_id']] = row
            if row['reasons']==['RANK1_CHANGED_CLOSE_OLD']:
                forward_protection[row['position_id']].append(typed_exit(row))
        elif command['kind']=='ManagementHandover':
            row = command['value']
            ledger_handovers[row['approval']['position_id'],AT(row['approval']['known_at'])] = row
    for item in run['projections']['management_closes']:
        command = item['command']
        ledger_closes[command['position_id'],AT(command['bar_end'])] = command
        row = item['obligation']
        if row is not None:
            orders[row['intent_id']] = row
            forward_protection[row['position_id']].append(typed_exit(row))
    for minute in execution.minutes:
        all_minutes[minute.execution.bar.physical_contract].append(minute)
    ends = {name:[m.execution.bar.bar_end for m in rows] for name,rows in all_minutes.items()}
    sessions = defaultdict(list)
    for item in execution.calendar:
        sessions[item.contract].extend(item.sessions)
    results, total = [], 0
    for legs in paths:
        opening = legs[0]
        require(opening.action=='OPEN','OPENING')
        name, begin, identity = opening.contract,opening.fill_at,opening.decision_id
        end = legs[-1].fill_at if legs[-1].action=='CLEAR' else AT(run['daily'][-1]['at'])
        marks = defaultdict(list)
        for at,row in managed[name]:
            if begin<=at<=end:
                marks[at].append(row)
        selected = sum(eligible(row) for rows in marks.values() for row in rows)
        if not selected:
            continue
        scope = slice(bisect_left(ends[name],begin),bisect_right(ends[name],end))
        protection = defaultdict(list)
        for obligation in forward_protection[identity]:
            protection[obligation.confirmed_at-TICK].append(obligation)
        summary = replay_position(run,legs,marks,all_minutes[name][scope],physical[name],sessions[name],
                                  (orders,protection,ledger_closes,ledger_handovers))
        require(len(summary['waits'])==selected,'WAIT_COVERAGE')
        total += selected
        results.append(summary)
    require(total==sum(eligible(row) for row in run['management']),'UNOWNED_WAIT')
    return dict(ticks=ticks,account=ACCOUNTS[ticks],rows=total,positions=results,
                categories=dict(Counter(row['episode_category'] for x in results for row in x['waits'])))


def report(prepared):
    fixed, marker, _ = (ROOT/'docs/research/subing-original-receipts72.md').read_bytes().partition('\n## 结果\n'.encode())
    require(marker and sha256(fixed).hexdigest()==PLAN,'PROTOCOL')
    return _wire(dict(protocol=PLAN,results=[audit(prepared,archive.read(SOURCE,label),ticks)
                                            for ticks,label in ACCOUNTS.items()]))


if __name__ == '__main__':
    result = report(history.prepare(market_only=True))
    print(history.base.entry.store(OUTPUT,result))
