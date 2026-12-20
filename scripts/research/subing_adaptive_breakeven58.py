"""Fixed 1R overlay from 42 on the three frozen ref/short continuous JM accounts."""
from collections import Counter, defaultdict
from dataclasses import asdict
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import SubmitExit
from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_adaptive_continuous56 as continuous
from scripts.research import subing_adaptive_cost52 as cost52
from scripts.research import subing_adaptive_holding53 as holding
from scripts.research import subing_adaptive_protect42 as protect42
from scripts.research import subing_adaptive_short54 as short


w, base = continuous.w, continuous.base
AT, TICK = short.AT, base.p9.TICK
ROOT = w.f.ROOT
OUTPUT = ROOT/'output/subing-adaptive-58/breakeven'
PLAN = '083cf8dea823f5c869b88299e3da9c0196b9a98a20925451d90b70ebf37dce99'
SOURCE = '212cd7ca537afd5a74a10f9118878b61334d280c8b5c68b20270438988d44fb4'
POLICY = 'subing_adaptive58_breakeven_06_completed_manager_r1_v1'
REASON = 'ADAPTIVE58_06_R1_COST_PROTECTION'
ZERO = D(0)


def check(ok, reason):
    if not ok:
        raise ValueError('BREAKEVEN58_' + reason)


def protocol():
    source = (ROOT/'docs/research/subing-adaptive-breakeven58.md').read_bytes()
    fixed, marker, _ = source.partition('\n## 结果\n'.encode())
    check(marker and sha256(fixed).hexdigest() == PLAN, 'PROTOCOL')
    protect42.check_plan()
    index = holding.read(continuous.OUTPUT, SOURCE)
    check((index['protocol'], index['version'], index['terms'], index['folds']) ==
          (continuous.PLAN, continuous.VERSION, list(w.TERMS.values()), list(w.FOLDS.values())) and
          tuple(w.FOLDS) == tuple(w.TERMS) == tuple(range(2, 10)), 'SOURCE')
    selected = {row['cost']: row for row in index['groups'] if row['arm'] == 'ref' and row['mode'] == 'short'}
    check(set(selected) == set(w.f.PROFILES) and len({row['account'] for row in selected.values()}) == 3, 'ACCOUNTS')
    return selected


def prepare(reference_signals):
    signals = {AT(row['at']): row for row in reference_signals}
    check(len(signals) == len(reference_signals) == 806, 'SIGNAL_IDENTITY')
    executions, markets, scales, frozen = [], defaultdict(list), [], {}
    for n in continuous.FOLDS:
        ex, tapes = w.prepare(n)
        executions.append(ex)
        scales.append(short.training.verdicts(n))
        for key, tape in tapes.items():
            markets[key].append(tape)
        rows = []
        for minute in ex.minutes:
            at = minute.execution.bar.bar_end
            if minute.active_rank1 and at in signals:
                row = signals.pop(at)
                check(row['contract'] == minute.execution.bar.physical_contract, 'SIGNAL_PHYSICAL')
                rows.append(row)
        frozen[n,'ref'] = rows
    check(not signals, 'UNBOUND_SIGNAL')
    combined = continuous.merge_execution(executions)
    physical = {key: continuous.join_contract(values) for key, values in markets.items()}
    return combined, physical, continuous.disjoint(scales), frozen


def money(fills, position, minute):
    """Same 42/06 rate equation, selecting the position's actual physical fills."""
    bar, terms = minute.execution.bar, minute.execution.facts
    side = position.side
    check(side in ('LONG', 'SHORT') and position.contract == bar.physical_contract == terms.physical_contract and
          fills and all((f.contract, f.side) == (position.contract, side) for f in fills), 'MONEY_PHYSICAL')
    sign = 1 if side == 'LONG' else -1
    gross = sum((f.gross for f in fills), ZERO)
    paid = sum((f.fee for f in fills), ZERO)
    weighted, coefficient = ZERO, ZERO
    for lot in position.lots:
        weighted += lot.price*lot.quantity
        kind = 'close_today' if lot.trading_day == bar.trading_day else 'close'
        coefficient += terms.fees.amount(kind, D(1), terms.multiplier)*lot.quantity
    remaining = (bar.close*position.quantity-weighted)*sign*terms.multiplier
    slope = sign*terms.multiplier*position.quantity-coefficient
    check(slope != 0, 'MONEY_DIVISION')
    price = (sign*terms.multiplier*weighted-gross+paid)/slope
    return gross+remaining-paid-coefficient*bar.close, price+sign*terms.tick_size


class Protection:
    def __init__(self):
        self.activated, self.first_trigger, self.requests = {}, set(), {}
        self.events = []

    def note(self, stage, at, position, **details):
        self.events.append(dict(stage=stage, at=at, position_id=position, **details))

    def receipts(self, fills):
        for fill in fills:
            if fill.decision_id in self.requests:
                check(fill.action == 'CLEAR', 'CANDIDATE_FILL_ACTION')
                self.note('FILL', fill.fill_at, self.requests[fill.decision_id], receipt=asdict(fill))

    def observe(self, replay, minute):
        book = replay.book
        bar = minute.execution.bar
        contract, at = bar.physical_contract, bar.bar_end
        position = book.positions.get(contract)
        if position is None:
            return
        identity = position.position_id
        row = book.management_closes.get((identity, at))
        if row is None:
            return
        command = row[0]
        period = book.management_period(contract)
        transferred = command.frequency != period.active_frequency
        previous, mark = replay.segments[contract][1].pair(command.frequency, at)
        known = command.confirmed_at
        check(minute.active_rank1 and minute.received_at == at and minute.facts_known_at <= known and
              (command.contract, command.close, command.source_identity, known) ==
              (contract, bar.close, mark.source, at+TICK) and
              (mark.close, mark.trading_day, mark.known_at) == (bar.close, bar.trading_day, known) and
              previous.known_at < at, 'MANAGER_CLOCK')
        fills = book.round_legs[contract]
        opening = fills[0]
        basis, plan = book.plans[identity]
        sign = 1 if position.side == 'LONG' else -1
        if plan.formula_price is None:
            return
        unit = (opening.price-plan.formula_price)*sign*opening.quantity*minute.execution.facts.multiplier
        if (unit <= 0 or opening.fill_at >= at or (basis.contract,basis.side) != (contract,position.side)
                or plan.status != 'P6_RISK_ESTIMATED'):
            return
        if identity not in self.activated:
            net, stop = money(fills, position, minute)
            if net >= unit:
                self.activated[identity] = known, stop
                self.note('ACTIVATED', known, identity, contract=contract, side=position.side, frequency=command.frequency,
                          quantity=position.quantity, mark=command.close, risk_unit=unit, threshold=unit,
                          net=net, protection=stop, manager_source=command.source_identity,
                          handover_to=period.active_frequency if transferred else None)
            return
        enabled, stop = self.activated[identity]
        if transferred or known <= enabled or (command.close-stop)*sign >= 0:
            return
        if identity not in self.first_trigger:
            self.first_trigger.add(identity)
            self.note('FIRST_TRIGGER', known, identity, contract=contract, quantity=position.quantity,
                      frequency=command.frequency, mark=command.close, protection=stop)
        pending = book.pending_exits.get(contract)
        if pending is not None:
            if pending.intent_id not in self.requests:
                self.note('COVERED_BY_ORIGINAL', known, identity, contract=contract,
                          existing=pending.intent_id, existing_action=pending.action, original_reasons=pending.reasons)
            return
        intent = ExitObligation(f'{identity}:{POLICY}:{at.isoformat()}', identity, contract, 'CLEAR',
                                position.quantity, position.quantity, known, (REASON,),
                                (PLAN, protect42.PLAN, command.source_identity))
        book.apply(SubmitExit(intent))
        check(book.pending_exits.get(contract) == intent, 'ACCOUNT_EXIT')
        replay.managers[contract].protect(intent)
        check(replay.managers[contract].pending == intent, 'MANAGER_EXIT')
        self.requests[intent.intent_id] = identity
        self.note('SUBMITTED', known, identity, contract=contract, intent=asdict(intent))


class Replay(continuous.Replay):
    def __init__(self, prepared, cost):
        super().__init__(prepared, 'ref', 'short', cost)
        self.protection = Protection()
        self.policy += ':'+POLICY+':'+PLAN
        book = self.book
        self.book = type(book)(payload_hash((book.run_id, self.policy)), book.policy, calendar=book.calendar)

    def advance(self, batch):
        before = len(self.book.fills)
        super().advance(batch)
        self.protection.receipts(self.book.fills[before:])
        active, = (minute for minute in batch if minute.active_rank1)
        self.protection.observe(self, active)


def candidates(run, market):
    stages = defaultdict(dict)
    ledger = holding.Ledger(run)
    for event in run['protection_events']:
        key, at = event['position_id'], AT(event['at'])
        stage = event['stage']
        known = stages[key]
        if stage == 'ACTIVATED':
            check(not known and D(event['net']) >= D(event['risk_unit']) == D(event['threshold']) > 0, 'ACTIVATION')
            known['activated'] = at
        elif stage == 'FIRST_TRIGGER':
            check(at > known['activated'] and 'first' not in known, 'FIRST_TRIGGER')
            known['first'] = at
        elif stage == 'COVERED_BY_ORIGINAL':
            check(at >= known['first'] and 'intent' not in known and event['existing'] in ledger.orders, 'COVERED')
        elif stage == 'SUBMITTED':
            order = event['intent']
            check(at >= known['first'] > known['activated'] and 'intent' not in known
                  and ledger.exits[order['intent_id']] == order and order['reasons'] == [REASON]
                  and ledger.rounds[key].quantity(at-TICK) == order['quantity'], 'INTENT')
            known['intent'] = order
        elif stage == 'FILL':
            leg = event['receipt']
            order = known['intent']
            minute = market[leg['contract'], at]
            check(order['intent_id'] == leg['decision_id'] and leg in ledger.rounds[key].exits
                  and at > max(AT(order['confirmed_at']), minute.facts_known_at) and
                  leg['bar_source'] == minute.execution.bar.source_identity, 'FILL_CLOCK')
        else:
            raise ValueError('BREAKEVEN58_UNKNOWN_STAGE')
    check(sum('intent' in value for value in stages.values()) == sum(
        order['reasons'] == [REASON] for order in ledger.exits.values()), 'CANDIDATE_ORDER_COVERAGE')
    for key, stage in stages.items():
        if 'intent' not in stage:
            continue
        order = stage['intent']
        stage['order_events'] = ledger.orders[order['intent_id']]
        check(stage['order_events'][0]['status']=='PENDING' and
              stage['order_events'][0]['at'] == order['confirmed_at'], 'CANDIDATE_ORDER_EVENT')
        stage['filled_quantity'] = sum(leg['quantity'] for leg in ledger.rounds[key].exits
                                       if leg['decision_id'] == order['intent_id'])
    return stages, ledger


def path_changes(reference, candidate, baseline_trace, candidate_trace, market):
    phases, after = candidates(candidate, market)
    before = holding.Ledger(reference)
    original = {(p.contract,p.side,AT(p.signal_at)):p for p in before.rounds.values()}
    updated = {(p.contract,p.side,AT(p.signal_at)):p for p in after.rounds.values()}
    findings = []
    ticks = base.costs.PROFILES[reference['costs']][1]
    for key in sorted(original.keys() | updated.keys()):
        old, new = original.get(key), updated.get(key)
        a = [] if old is None else [old.opening,*old.exits]
        b = [] if new is None else [new.opening,*new.exits]
        if short.fill_semantics(a,before) == short.fill_semantics(b,after):
            continue
        stage = phases.get(new.position, {}) if new else {}
        why = ('PROTECTION_FILLED' if stage.get('filled_quantity') else 'PROTECTION_SUBMITTED' if 'intent' in stage else
               'LOST_ENTRY' if new is None else 'ADDED_ENTRY' if old is None else 'LATER_PATH_CHANGE')
        if new is None or old is None:
            absent = candidate_trace if new is None else baseline_trace
            absent_reason = cost52.missing_reason(key, absent, market, ticks)
        else:
            absent_reason = None
        left, right = (v[0].get(key,cost52.Episode()) for v in (baseline_trace, candidate_trace))
        orig_net = D(old.closed['net']) if old and old.closed else None
        new_net = D(new.closed['net']) if new and new.closed else None
        winner = None
        if orig_net is not None and orig_net > 0:
            if new is None:
                winner = 'WINNER_ENTRY_LOST'
            elif new_net is None:
                winner = 'WINNER_ROUND_NOT_CLOSED'
            elif new_net <= 0:
                winner = 'WINNER_BECAME_NONPOSITIVE'
            elif new_net < orig_net:
                winner = 'WINNER_PROFIT_REDUCED'
        findings.append(dict(contract=key[0],side=key[1],signal=key[2],kind=why,missing_open_reason=absent_reason,
                             winner=winner,before=a,after=b,before_net=orig_net,after_net=new_net,
                             phase=stage,realized_delta=right.realized-left.realized,
                             settled_delta=right.realized+right.settled-left.realized-left.settled,
                             close_delta=right.realized+right.marked-left.realized-left.marked))
    return findings, phases


def compare(ex, market, reference, candidate):
    check(all(reference[k] == candidate[k] for k in ('arm','mode','costs','terms','factors','scale','signals',
                                                    'signal_decisions','minute_count','withheld')), 'PAIR_INPUTS')
    end = next(m for m in reversed(ex.minutes) if m.active_rank1)
    settlement = ex.settlement[end.execution.bar.trading_day]
    before, after = (w.inspect(r,end) for r in (reference,candidate))
    old_trace, new_trace = (cost52.trace(r,market,end,settlement) for r in (reference,candidate))
    relative = continuous.equity_path(candidate,ex)
    rows, phases = path_changes(reference,candidate,old_trace,new_trace,market)
    deltas = {k: after[k]-before[k] for k in ('net','close','realized','fees','drawdown')}
    check((sum((r['settled_delta'] for r in rows),ZERO), sum((r['close_delta'] for r in rows),ZERO),
           sum((r['realized_delta'] for r in rows),ZERO)) == (deltas['net'],deltas['close'],deltas['realized']), 'ATTRIBUTION')
    counts = Counter(row['stage'] for row in candidate['protection_events'])
    winners = Counter(r['winner'] for r in rows if r['winner'])
    if not counts['SUBMITTED']:
        for key in ('fills','order_events','attempts','management','ledger_commands','daily','closed',
                    'switches','positions','pending','projections'):
            check(short.neutral(reference[key],reference['run_id']) == short.neutral(candidate[key],candidate['run_id']),
                  'UNCHANGED_' + key)
    return dict(before=before,after=after,deltas=deltas,relative_dd=relative,stages=counts,protected_rounds=len(phases),
                changes=rows,winner_changes=winners,closed_winner_profit_removed=sum((r['before_net']-r['after_net'] for r in rows
                    if r['winner'] in ('WINNER_BECAME_NONPOSITIVE','WINNER_PROFIT_REDUCED')),ZERO),
                unfilled_protection_requests=sum('intent' in p and not p['filled_quantity'] for p in phases.values()))


def study():
    scope = protocol()
    refs = {cost: holding.read(continuous.OUTPUT/'accounts', row['account']) for cost,row in scope.items()}
    signals = refs['base']['signal_decisions']
    check(all(row['signal_decisions']==signals for row in refs.values()), 'REFERENCE_SIGNALS')
    prepared = prepare(signals)
    ex = prepared[0]
    market = {(m.execution.bar.physical_contract,m.execution.bar.bar_end):m for m in ex.minutes}
    check(len(market) == len(ex.minutes), 'MARKET_IDENTITY')
    results = []
    for cost in w.f.PROFILES:
        reference = refs[cost]
        rerun = continuous.Replay(prepared,'ref','short',cost).drive()
        check(payload_hash(continuous.audited_report(rerun)) == scope[cost]['account'], 'BASELINE_REPLAY')
        run = Replay(prepared,cost).drive()
        body = continuous.audited_report(run)
        body.update(protocol=PLAN,source=scope[cost]['account'],protection_policy=POLICY,
                    protection_source_protocol=protect42.PLAN,protection_events=run.protection.events)
        body = _wire(body)
        result = compare(ex,market,reference,body)
        receipt = base.entry.store(OUTPUT/'accounts',body).stem
        results.append(dict(cost=cost,reference=scope[cost]['account'],account=receipt,**result))
        print(cost,receipt,dict(result['stages']),result['deltas']['net'],flush=True)
    return base.entry.store(OUTPUT,dict(version=POLICY,protocol=PLAN,source=SOURCE,protection_source=protect42.PLAN,rows=results))


if __name__ == '__main__':
    print(study())
