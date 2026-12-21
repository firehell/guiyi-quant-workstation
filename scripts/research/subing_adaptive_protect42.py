"""Fixed completed-manager exit overlays on three opened JM2605 development windows."""

from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original.account import SubmitExit
from guiyi_quant.subing_original.decision import apply_account_protection
from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_adaptive_evaluation as evaluation
from scripts.research import subing_adaptive_exit40 as diagnostic
from scripts.research import subing_adaptive_window40 as window40
from scripts.research import subing_candidate38 as timed
from scripts.research import subing_joint36 as joint


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'output/subing-adaptive-42/protect'
PLAN_FILE = ROOT / 'docs/research/subing-adaptive-protect42.md'
PLAN = 'c8991fe0a1373f2f653d8c4f36146f872501db664f4aa1ee88aceeecbb12a915'
POLICY = 'subing_adaptive_protect42_completed_manager_v1'
CONTRACT = joint.CONTRACT
CODES = ('06', '07', '08')
LEVELS = diagnostic.THRESHOLDS
WINDOW40_INPUT = 'a70fe015aaf68c1d6c712d860042afd7f4c95e06813aa7192479dcf64859db57'
WINDOW40_PLUS = '283a1888ccd4937480aa995728f036a61b8a0f444ef76a0c0ff48b0d1464688c'
WINDOW40_RUN = '5dc1c33d033ec2956a58baa03c8175930bd9d021ead097b9111802146078c845'


def check_plan():
    text, sep, _ = PLAN_FILE.read_bytes().partition('\n## 核验结果\n'.encode())
    if not sep or sha256(text).hexdigest() != PLAN:
        raise ValueError('PROTECT42_PROTOCOL_DRIFT')


def _previous_and_atr(data):
    result = {}
    for freq, frames in data[3].items():
        sources = [(bar.high, bar.low, bar.close) for bar in data[2][freq]]
        sources.extend((D(row['high']), D(row['low']), D(row['close'])) for row in frames.values())
        previous = None
        seed, atr = [], None
        values = []
        for high, low, close in sources:
            true_range = high-low if previous is None else max(high-low, abs(high-previous), abs(low-previous))
            previous = close
            if atr is None:
                seed.append(true_range)
                if len(seed) == 14:
                    atr = sum(seed, D(0))/14
            else:
                atr += (true_range-atr)/14
            values.append(atr)
        current = list(frames.items())
        current_values = values[-len(current):]
        result[freq] = {at: (row, old, value) for ((at, row), (_, old), value) in
                        zip(current[1:], current[:-1], current_values[1:], strict=True)}
    return result


def _money(book, minute, position):
    bar, facts = minute.execution.bar, minute.execution.facts
    fills = book.round_legs[CONTRACT]
    direction = diagnostic.SIDES[position.side]
    gross = sum((fill.gross for fill in fills), D(0))
    fees = sum((fill.fee for fill in fills), D(0))
    weighted_prices, fee_coefficient = D(0), D(0)
    for lot in position.lots:
        weighted_prices += lot.price*lot.quantity
        key = 'close_today' if lot.trading_day == bar.trading_day else 'close'
        fee_coefficient += facts.fees.amount(key, D(1), facts.multiplier) * lot.quantity
    remaining = (bar.close*position.quantity-weighted_prices)*direction*facts.multiplier
    liquidation_fee = fee_coefficient*bar.close
    slope = direction*facts.multiplier*position.quantity-fee_coefficient
    if slope == 0:
        raise ValueError('PROTECT42_COST_DIVISION')
    breakeven = (direction*facts.multiplier*weighted_prices-gross+fees)/slope
    return gross+remaining-fees-liquidation_fee, breakeven+direction*facts.tick_size


class Protection:
    """Causal protection progression. Probe mode sees the original path but cannot submit orders."""

    def __init__(self, code, level, factors, *, probe=False):
        self.code, self.level, self.factors, self.probe = code, level, factors, probe
        self.state = {}
        self.events = []
        self.requests = {}

    @property
    def key(self):
        return self.code + '_r' + str(self.level)

    def _event(self, key, at, stage, **details):
        self.events.append(dict(position_id=key, at=at, stage=stage, **details))

    def receipts(self, fills):
        for fill in fills:
            if fill.decision_id in self.requests:
                key = self.requests[fill.decision_id]
                state = self.state[key]
                self._event(key, fill.fill_at, 'FILL', decision_id=fill.decision_id, fill_id=fill.fill_id,
                            action=fill.action, quantity=fill.quantity, price=fill.price)
                if fill.action == 'REDUCE':
                    state['reduced_at'] = fill.fill_at

    def _submit(self, replay, position, state, command, action, quantity, cause, level):
        key = position.position_id
        at = command.confirmed_at
        book = replay.account
        if not state['first_trigger']:
            state['first_trigger'] = at
            self._event(key, at, 'FIRST_TRIGGER', action=action, quantity=quantity, reason=cause,
                        protection=level)
        pending = book.pending_exits.get(CONTRACT)
        if pending is not None:
            if pending.intent_id not in self.requests:
                self._event(key, at, 'COVERED_BY_ORIGINAL', existing=pending.intent_id, existing_action=pending.action,
                            requested_action=action, quantity=quantity, reason=cause)
            return False
        if self.probe:
            self._event(key, at, 'WOULD_SUBMIT', action=action, quantity=quantity, reason=cause)
            state['probe_done'] = True
            return False
        intent = ExitObligation(f'{key}:{POLICY}:{self.key}:{action}:{command.bar_end.isoformat()}',
                                key, CONTRACT, action, quantity, quantity, at, (cause,),
                                (PLAN, command.source_identity))
        book.apply(SubmitExit(intent))
        if book.pending_exits.get(CONTRACT) != intent:
            raise ValueError('PROTECT42_ACCOUNT_REJECTED_EXIT')
        self.requests[intent.intent_id] = key
        self._event(key, at, 'SUBMITTED', intent=asdict(intent))
        owner = replay.long if position.side == 'LONG' else replay.short.engine
        if action == 'CLEAR':
            if position.side == 'LONG':
                owner.state = apply_account_protection(owner.state, intent)
            else:
                replay.short._synchronize_clear(intent)
        else:
            held = replace(owner.state.exit_state, pending=intent)
            owner.state = replace(owner.state, as_of=at, exit_state=held)
            if position.side == 'SHORT':
                owner.position = replace(owner.position, decision=owner.state)
                replay.short.cursor = replace(replay.short.cursor, position=owner.position, safe_handover_run=0)
        replay._assert_strategy_ownership()
        return True

    def observe(self, replay, minute):
        account = replay.account
        position = account.positions.get(CONTRACT)
        if position is None:
            return
        at = minute.received_at
        row = account.management_closes.get((position.position_id, at))
        if row is None:
            return
        command = row[0]
        managing = account.management_period(CONTRACT)
        # The command proves the old manager's closing mark even if it then handed over.
        # It can arm protection; actions on the new basis wait for its first own completed mark.
        transferred = command.frequency != managing.active_frequency
        if minute.facts_known_at > command.confirmed_at:
            return
        source, previous, atr = self.factors[command.frequency][at]
        if (source['trading_day'] != str(minute.execution.bar.trading_day) or D(source['close']) != command.close
                or command.close != minute.execution.bar.close or command.confirmed_at != at+joint.TICK):
            raise ValueError('PROTECT42_PHYSICAL_MANAGER_CLOCK')
        fills = account.round_legs[CONTRACT]
        opening = fills[0]
        basis, plan = account.plans[position.position_id]
        sign = diagnostic.SIDES[position.side]
        unit = (opening.price-plan.formula_price)*sign*opening.quantity*minute.execution.facts.multiplier
        if (unit <= 0 or opening.fill_at >= at or basis.contract != CONTRACT or basis.side != position.side
                or plan.status != 'P6_RISK_ESTIMATED'):
            return
        state = self.state.setdefault(position.position_id, dict(
            activation=None, first_trigger=None, peak=command.close, stop=None, reduced_at=None,
            reduction_submitted=False, probe_done=False,
        ))
        if state['probe_done']:
            return
        if (command.close-state['peak'])*sign > 0:
            state['peak'] = command.close
        net, cost = _money(account, minute, position)
        if state['activation'] is None:
            if net >= self.level*unit and (self.code != '07' or atr is not None):
                state['activation'] = command.confirmed_at
                state['stop'] = cost if self.code == '06' else state['peak']-sign*2*atr if self.code == '07' else None
                self._event(position.position_id, command.confirmed_at, 'ACTIVATED', frequency=command.frequency,
                            quantity=position.quantity, mark=command.close, net=net, risk_unit=unit,
                            threshold=self.level*unit, protection=state['stop'],
                            handover_to=managing.active_frequency if transferred else None)
            return
        if transferred:
            return
        if self.code == '08' and not state['reduction_submitted'] and position.quantity > 1:
            if ((D(str(source['ema']))-D(str(previous['ema'])))*sign <= 0
                    and (command.close-D(previous['close']))*sign < 0):
                stop = D(source['low'] if position.side == 'LONG' else source['high'])
                sent = self._submit(replay, position, state, command, 'REDUCE', 1, 'ADAPTIVE42_TREND_REDUCTION', stop)
                if sent:
                    state['reduction_submitted'], state['stop'] = True, stop
            return
        stop = state['stop']
        if (stop is not None and (self.code != '08' or state['reduced_at'] is not None and state['reduced_at'] < at)
                and (command.close-stop)*sign < 0):
            self._submit(replay, position, state, command, 'CLEAR', position.quantity,
                         'ADAPTIVE42_PROTECTION_' + self.code, stop)
            return
        if self.code == '07' and atr is not None:
            candidate = state['peak']-sign*2*atr
            if (candidate-stop)*sign > 0:
                state['stop'] = candidate


class _Protected(joint._Joint):
    def __init__(self, prepared, gate, actions, key, monitors):
        signals = joint.longs._physical_crosses(prepared)
        # For controlled rounds only one genuine opening decision is admitted.
        selected = {row['at']: signals[row['at']] for row in actions}
        self._initialize(prepared, gate.data, actions, key, selected, gate, POLICY,
                         long_factory=timed.timing.TimedLongReplay)
        self.monitors = monitors

    def _advance(self, minute, before):
        offset = len(self.account.fills)
        super()._advance(minute, before)
        for watcher in self.monitors:
            watcher.receipts(self.account.fills[offset:])
            watcher.observe(self, minute)


def _native_inputs():
    for batch in (36, 37):
        prepared, gate, actions, _, market = timed._window(batch)
        _, confirmation = diagnostic.SOURCES[str(batch)]
        frozen = diagnostic._read(38, confirmation)
        yield (str(batch), prepared, gate, actions, market, frozen['accounts']['timed'], frozen['audits']['timed'])
    frozen = window40.load('inputs', WINDOW40_INPUT)
    prepared, gate, signal = window40.prepare(frozen, WINDOW40_INPUT)
    keys = ('at', 'side', 'action', 'range_reason', 'source', 'last_reference')
    actions = tuple({key: row[key] for key in keys} for row in signal)
    market = window40.market(gate.data, window40.load('plus', WINDOW40_PLUS))
    source = window40.load('replay', WINDOW40_RUN)
    if source['signals'] != _wire(signal) or source['input_sha256'] != WINDOW40_INPUT:
        raise ValueError('PROTECT42_WINDOW40_SIGNAL_BINDING')
    yield '40', prepared, gate, actions, market, source['run'], source['proof']


def _wire_report(run, reference, name):
    report = joint._account_report(run, policy=POLICY, scope=reference['scope'],
                                   input_hash=reference['input_signal_sha256'], applied_hash=run.digest,
                                   entry_policy=reference['source_policies']['entry'],
                                   long_policy=f"{reference['source_policies']['long']}:{POLICY}:{name}")
    report['source_policies']['short'] = f"{reference['source_policies']['short']}:{POLICY}:{name}"
    report['listing_archive_sha256'] = reference['listing_archive_sha256']
    return report


def _continuous(item, factors):
    name, prepared, gate, actions, market, baseline, base_proof = item
    witness = timed.audit._physical_witnesses(market, gate.data)
    before = evaluation.evaluate(baseline, base_proof)
    results = {}
    for code in CODES:
        for threshold in LEVELS:
            watch = Protection(code, threshold, factors)
            label = watch.key
            run = _Protected(prepared, gate, actions, label, (watch,)).drive()
            report = _wire_report(run, baseline, label)
            proof = timed.audit._reconcile(report, market, *witness)
            measured = evaluation.evaluate(report, proof)
            paired = evaluation.paired(before, measured, changed_policies=('long', 'short'))
            results[label] = dict(evaluation=measured, paired=paired, events=watch.events,
                                  closed_rounds=report['rounds'], fills=report['fills'],
                                  no_new_order=len(watch.requests) == 0,
                                  rule_sources=report['source_policies'], market_sha256=report['market_sha256'],
                                  binding=dict(account_sha256=payload_hash(report), proof_sha256=payload_hash(proof)))
    return dict(reference=before, candidates=results)


def _match_opening(expected, actual):
    return all(expected[key] == actual[key] for key in ('bar_end', 'fill_at', 'side', 'quantity', 'price'))


def _isolate(prepared, gate, market, action, reference_fill, monitor, label):
    run = _Protected(prepared, gate, (action,), label, monitor)
    signal_at = action['at']
    day = market.rows[signal_at][1]
    begin = next(at for at in market.timeline if market.rows[at][1] == day)
    book = run.account
    for minute in run.long.minutes[market.index[begin]:]:
        before = run._owned()
        run._advance(minute, before)
        if minute.received_at == signal_at:
            run._candidate(minute, action, before)
        if book.closed_rounds or minute.received_at > signal_at and not (book.pending_opens or book.positions):
            break
    if not book.fills:
        return dict(status='NO_OPEN_RECEIPT', candidate=run.candidates[-1])
    fills = _wire(list(map(asdict, book.fills)))
    if not _match_opening(reference_fill, fills[0]):
        return dict(status='OPEN_RECEIPT_DIFFERS', opening=fills[0])
    commands = tuple(joint.ledger.record(command) for command in book.tape)
    restored = joint.ledger.restore(book.run_id, book.policy, commands, calendar=book.calendar)
    if joint.ledger.projection(restored) != joint.ledger.projection(book):
        raise ValueError('PROTECT42_ISOLATED_RESTART')
    opening_basis, opening_plan = book.plans[fills[0]['decision_id']]
    if book.closed_rounds:
        round_, = book.closed_rounds
        closed = _wire(dict(asdict(round_), side=fills[0]['side']))
        result = diagnostic.round_path(
            closed, fills, _wire((asdict(opening_basis), asdict(opening_plan))), market,
            management=[_wire(asdict(command)) for command, _, _ in book.management_closes.values()],
        )
        return dict(status='SAME_OPEN_CLOSED', final_net=result['final_net'], fees=result['fees'],
                    closed_at=result['close_at'], fills=fills, journal_sha256=payload_hash(commands))
    return dict(status='SAME_OPEN_STILL_HELD', terminal_equity=book.equity(), fills=fills,
                terminal_quantity=book.positions[CONTRACT].quantity, pending=bool(book.pending_exits),
                journal_sha256=payload_hash(commands))


def _opening_map(baseline):
    index = {row['fill_id']: row for row in baseline['fills']}
    requests = {row['request_id']: row for row in baseline['candidates'] if 'request_id' in row}
    output = []
    for item in baseline['rounds']:
        fill = index[item['fill_ids'][0]]
        candidate = requests[fill['decision_id']]
        if candidate['action'] != joint.OPEN[item['side']]:
            raise ValueError('PROTECT42_FIXED_OPEN_SCOPE')
        output.append((datetime.fromisoformat(candidate['at']), item, fill))
    return output


def _controlled(item, factors):
    name, prepared, gate, actions, market_raw, baseline, _ = item
    market = diagnostic.MarketWindow(gate.data, market_raw)
    known_actions = {row['at']: row for row in actions}
    comparisons = []
    for at, original, expected in _opening_map(baseline):
        action = known_actions[at]
        probes = [Protection(code, level, factors, probe=True) for code in CODES for level in LEVELS]
        reference = _isolate(prepared, gate, market, action, expected, probes, 'given_reference')
        aligned = reference['status'] == 'SAME_OPEN_CLOSED'
        results = {}
        for watch in probes:
            if not aligned:
                results[watch.key] = dict(status='NO_CLOSED_FIXED_REFERENCE')
                continue
            change = any(event['stage'] == 'WOULD_SUBMIT' for event in watch.events)
            if not change:
                results[watch.key] = dict(**reference, comparison='IDENTICAL_PATH_NO_NEW_ORDER',
                                          events=watch.events, net_change=D(0))
                continue
            active = Protection(watch.code, watch.level, factors)
            alternative = _isolate(prepared, gate, market, action, expected, (active,), active.key)
            difference = (alternative['final_net']-reference['final_net']
                          if alternative['status'] == 'SAME_OPEN_CLOSED' else None)
            results[watch.key] = dict(**alternative, comparison='FIXED_OPEN', events=active.events,
                                      net_change=difference)
        comparisons.append(dict(signal=at, original_round_id=original['round_id'],
                                original_net=D(original['gross'])-D(original['fees']),
                                reference=reference, candidates=results))
    return comparisons


def study(*, only=None):
    check_plan()
    windows = {}
    for item in _native_inputs():
        key, _, gate, *_ = item
        if only is not None and key not in only:
            continue
        factors = _previous_and_atr(gate.data)
        windows[key] = dict(continuous=_continuous(item, factors), controlled=_controlled(item, factors))
    return _wire(dict(policy=POLICY, plan=PLAN, scope='DEVELOPMENT_ONLY', independent_score=None, windows=windows))


def store(report):
    raw = json.dumps(report, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    path = OUT / (sha256(raw).hexdigest()+'.json')
    OUT.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as handle:
            handle.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('PROTECT42_OUTPUT_DRIFT')
    return path


if __name__ == '__main__':
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument('--window', action='append', choices=('36', '37', '40'))
    options = parser.parse_args()
    report = study(only=set(options.window) if options.window else None)
    path = store(report)
    print(path)
    for name, window in report['windows'].items():
        for key, row in window['continuous']['candidates'].items():
            print(name, key, row['evaluation']['net'], row['paired']['net_change'],
                  Counter(event['stage'] for event in row['events']))
