"""Recompute admission, duties and diagnostic pauses on the already opened training journal."""

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal as D
import gzip
from hashlib import sha256
from itertools import groupby, islice
import json
from pathlib import Path
import subprocess
import sys

from app.backtest_center.codec import digest
from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_capital16 as capital
from guiyi_quant import subing_original_discipline as discipline
from guiyi_quant import subing_original_risk14 as one_lot
from guiyi_quant import subing_original_risk17 as risk
from guiyi_quant.subing_original.account import MinuteBatch, OriginalAccount, SubmitExit, SubmitOpenings
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_sizing as sizing
from scripts.research.subing_original_batch6 import encoded, publish
from scripts.research.subing_original_discipline import _windows
from scripts.research.subing_original_training_chain import trade_chains


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-original-evidence-17/risk'
REFERENCE = {
    'output/subing-original-evidence-14/risk.json': '9d53525bda560a08a7c9c4cc3f95b1a23f8ca5b743dc5f8d1db36817c6528dd5',
    'output/subing-original-evidence-15/short/report-v3.json': '8feaf0abf4ab77d50c98874faf1a8ce1e4259d90ff7bb77a4d0bd186da67f46e',
    'output/subing-original-evidence-16/capital/report.json': 'f761b2a401417f02dbf0dada1c5c620778903125c8f3c02371ebe39f6a8c7063',
    'output/subing-original-evidence-16/protection/report-v4.json': 'c97d026701b297dc486e8e9638e185ef8b2134ac607b1d186b7a8d11e128ea03',
    'output/subing-original-discipline-10/sizing/audit.json': 'fe4cf6d6fba63ecfe8d91db8360046775225d970ebf39795110befeeb37b3f8d',
}


def _loads():
    files = {name: sizing._verified(sizing.INPUT / name, expected) for name, expected in sizing.PINNED.items()}
    report, chains = (json.loads(files[name]) for name in ('report.json', 'chains.json'))
    if ((report['since'], report['through']) != tuple(map(str, sizing.WINDOW)) or report['contract'] != 'JM2605'
            or report['mode'] != 'OPENED_TRAINING_REPLAY_ONLY' or report['original_blind_scoring'] is not False
            or not report['entry_simulation_clock'].startswith('AFTER_ANSWER_RESEARCH_ONLY;')
            or report['automatic_price_stop'] is not False or report['interruption'] is not None
            or chains['report_sha256'] != sizing.PINNED['report.json']
            or chains['account_tape_sha256'] != sizing.PINNED['account-tape.jsonl.gz']
            or _wire(trade_chains(report['fills'])) != chains['trades']):
        raise ValueError('RISK17_TRAINING_IDENTITY')
    rows = gzip.decompress(files['account-tape.jsonl.gz']).splitlines()
    return report, chains, tuple(journal._command(json.loads(line)) for line in rows)


def _at(command):
    if isinstance(command, MinuteBatch):
        return max(minute.received_at for minute in command.rows)
    if isinstance(command, SubmitExit):
        return command.obligation.confirmed_at
    return command.confirmed_at


class Replay:
    def __init__(self, report):
        self.report = report
        self.account = OriginalAccount(report['run_id'], sizing._policy(report))
        self.state = risk.initial_state(self.account.run_id, 'jm')
        self.requests = {}
        self.active_round = None
        self.rounds = []
        self.round_diagnostic = 0
        self.round_trigger = None
        self.day_diagnostics = {}
        self.carry_days = []
        self.windows = _windows(report['minute_days'], datetime.fromisoformat(report['minute_days'][0]['sessions'][0]['start'])
                                - timedelta(microseconds=1))
        self.candidates = {item['simulation_only_intent_id']: item for item in report['candidates']
                           if 'simulation_only_intent_id' in item}
        self.trace = []
        self.fills_seen = self.orders_seen = self.minutes = self.checkpoints = 0
        self.states = Counter()
        self.chain = sha256()
        self.restart_checkpoint = None
        self.technical_stops = set()

    def _candidate(self, request, at):
        raw = self.candidates[request.decision_id]
        minute = self.account.marks[request.contract]
        bar = minute.execution.bar
        if ((request.product, request.contract, request.side, request.protective_stop) != ('jm', 'JM2605', 'LONG', False)
                or datetime.fromisoformat(raw['bar_end']) != bar.bar_end or bar.bar_end != at
                or raw['day'] != str(bar.trading_day) or raw['signal']['counterfactual'] is not False
                or raw['signal']['status'] != 'OPEN' or raw['signal']['intent'] is not None
                or raw['signal']['model_sha256'] != self.report['model_sha256'] or request.quantity != 4
                or self.account.rank1.get(request.product) != request.contract):
            raise ValueError('RISK17_REQUEST_IDENTITY')
        entry = capital.EntryPrice(request.contract, bar.trading_day, '15m', request.side, bar.close, at, bar.source_identity)
        # Dated execution facts and bounds are valid inside this tape only. No
        # independent source supplies the Original budget, stop or authorization.
        execution = capital.ExecutionReceipt(minute.execution.facts, minute.facts_known_at, minute.minimum_order,
                                             minute.maximum_order, 'FROZEN_MINUTE_RESEARCH_ORDER_BOUNDS')
        return risk.Candidate(request.decision_id, self.account.run_id, raw['signal']['model_sha256'], bar.bar_end,
                              at, None, None, None, entry, request.quantity, execution=execution)

    def _round_receipts(self, new_fills):
        receipts = []
        for fill in new_fills:
            if fill.action == 'OPEN':
                if self.active_round is not None or fill.decision_id not in self.requests:
                    raise ValueError('RISK17_OPEN_FILL_LINK')
                if fill.bar_end <= self.requests[fill.decision_id]['at']:
                    raise ValueError('RISK17_OPEN_FILL_CLOCK')
                self.active_round = [fill.quantity, [fill]]
                continue
            if self.active_round is None or self.active_round[0] < fill.quantity:
                raise ValueError('RISK17_EXIT_FILL_LINK')
            self.active_round[0] -= fill.quantity
            self.active_round[1].append(fill)
            if self.active_round[0]:
                continue
            opening, *exits = self.active_round[1]
            if (any((leg.contract, leg.side) != (opening.contract, opening.side) for leg in exits)
                    or fill.fill_at <= opening.fill_at):
                raise ValueError('RISK17_ROUND_SAME_POSITION_CLOCK')
            legs = (opening, *exits)
            round_ = risk.ClosedRound(opening.decision_id, opening.contract, '15m', opening.quantity,
                tuple(leg.fill_id for leg in legs), fill.fill_at, fill.trading_day,
                sum((leg.gross for leg in legs), D(0)), sum((leg.fee for leg in legs), D(0)))
            self.round_diagnostic = one_lot.updated_streak(self.round_diagnostic, round_.gross - round_.fees)
            if self.round_diagnostic == one_lot.STREAK_TRIGGER and self.round_trigger is None:
                self.round_trigger = fill.fill_at
            self.rounds.append({**asdict(round_), 'net': round_.gross - round_.fees,
                'whole_round_net_count_on_four_lots_only': self.round_diagnostic,
                'positive_price_stop_receipt': any(leg.decision_id in self.technical_stops for leg in exits),
                'exit_fill_quantities': [leg.quantity for leg in exits]})
            receipts.append(round_)
            self.active_round = None
        return tuple(receipts)

    def _checkpoint(self, at, orders, receipts, *, candidate=None):
        account, day = self.account, self.account.day
        minute = account.marks['JM2605']
        if not account.last_received_at <= at <= account.last_received_at + timedelta(microseconds=1):
            raise ValueError('RISK17_LEDGER_RECEIPT_CLOCK')
        next_session = next((window for window in self.windows[day] if window.start < at <= window.end), None)
        live_opens = tuple(p.decision_id for p in account.pending_opens.values())
        live_exits = tuple(p.intent_id for p in account.pending_exits.values())
        terminal = {item.decision_id: item.status for item in orders if item.status in
                    ('FILLED', 'REJECTED', 'CANCELLED', 'SUPERSEDED')}
        # Distinguish partial exits from terminal receipt and replacement.
        resolved_opens = tuple(key for key in terminal if key in self.requests or candidate and key == candidate.decision_id)
        resolved_exits = tuple(key for key, status in terminal.items() if key not in resolved_opens
                              and key not in live_exits and status in ('FILLED', 'SUPERSEDED'))
        qty = sum(p.quantity for p in account.positions.values())
        reading = discipline.LedgerReading(account.run_id, day, at, minute.execution.bar.source_identity,
            discipline.EQUITY_NET, account.day_start, account.valuation()['equity'], qty, live_exits, resolved_exits)
        event = discipline.DisciplineEvent(account.run_id, 'jm', at, f'{account.run_id}:{at.isoformat()}',
                                           next_session, reading)
        return risk.Checkpoint(event, qty, live_opens, resolved_opens, receipts, candidate,
                               closed_rounds_complete=True)

    def _minima(self, at, reading):
        net, crossed = one_lot.daily_limit(reading.start_equity, reading.equity)
        item = self.day_diagnostics.setdefault(str(reading.trading_day), {
            'fixed_start_equity': reading.start_equity, 'minimum_net': net, 'minimum_at': at,
            'first_5000_on_actual_four_lot_equity_diagnostic': None, 'actual_training_halt_first_at': None,
            'first_5000_ledger': None,
        })
        if item['fixed_start_equity'] != reading.start_equity:
            raise ValueError('RISK17_DAILY_BASIS_DRIFT')
        if item['minimum_net'] > net:
            item.update(minimum_net=net, minimum_at=at)
        if crossed and item['first_5000_on_actual_four_lot_equity_diagnostic'] is None:
            item['first_5000_on_actual_four_lot_equity_diagnostic'] = at
            item['first_5000_ledger'] = {'net': net, 'quantity': reading.quantity, 'pending_exits': reading.pending_exits,
                                       'price_source': reading.source_identity}
        if self.account.day_halted and item['actual_training_halt_first_at'] is None:
            item['actual_training_halt_first_at'] = at

    def step(self, at, group):
        account = self.account
        last_day = account.day
        previous_quantity = sum(p.quantity for p in account.positions.values())
        previous_opens = self.state.pending_opens
        previous_exits = self.state.discipline.pending_exits
        before, before_outcome = None, None
        receipts = ()
        for command in group:
            if isinstance(command, SubmitOpenings):
                request, = command.requests
                if before is not None or request.decision_id in self.requests:
                    raise ValueError('RISK17_DUPLICATE_REQUEST_CHECKPOINT')
                candidate = self._candidate(request, at)
                existing_orders = account.order_events[self.orders_seen:]
                before = self._checkpoint(at, existing_orders, receipts, candidate=candidate)
                _, before_outcome = risk.advance(self.state, before)
                self.requests[request.decision_id] = {
                    'id': request.decision_id, 'at': at, 'trading_day': account.day, 'source': request.evidence_id,
                    'minute_source': before.event.ledger.source_identity, 'model_after_history': True,
                    'actual_requested_lots': request.quantity, 'actual_risk_probe': request.risk_stop,
                    'actual_automatic_stop': False, 'decision_reference': candidate.entry.price,
                    'ledger_before': asdict(before.event.ledger), 'opening_review': asdict(before_outcome),
                    'original_requirements_missing': ('APPROVED_DAILY_LIMIT_AND_RECOVERY_SCOPE', 'APPROVED_STREAK_METHOD',
                        'QUALIFIED_CURRENT_ORIGINAL_ENTRY', 'AT_DECISION_TECHNICAL_STOP_AND_APPROVED_TRADE_BUDGET',
                        'ORIGINAL_COST_AND_ACCOUNT_FUNDING_AUTHORITY'),
                    'prior_closed_rounds': len(self.rounds),
                    'one_lot_style_count_on_four_lots_only': self.round_diagnostic,
                    'terminal': None,
                }
            if isinstance(command, MinuteBatch):
                self.minutes += 1
            account.apply(command)
            if isinstance(command, MinuteBatch):
                receipts += self._round_receipts(account.fills[self.fills_seen:])
            self.fills_seen = len(account.fills)
        orders = account.order_events[self.orders_seen:]
        self.orders_seen = len(account.order_events)
        for order in orders:
            if order.decision_id in self.requests and order.status in ('FILLED', 'REJECTED', 'CANCELLED'):
                item = self.requests[order.decision_id]
                if item['terminal'] is not None or order.at < item['at'] or order.status == 'FILLED' and order.at <= item['at']:
                    raise ValueError('RISK17_TERMINAL_ORDER_CLOCK')
                item['terminal'] = asdict(order)
            if (order.reason == 'RESEARCH_EXPLICIT_PRICE_STOP' and order.status == 'PENDING'
                    and order.decision_id not in self.requests):
                self.technical_stops.add(order.decision_id)
        checkpoint = self._checkpoint(at, orders, receipts)
        state, outcome = risk.advance(self.state, checkpoint)
        self.state = state
        self.checkpoints += 1
        self.states[outcome.status] += 1
        self._minima(at, checkpoint.event.ledger)
        projection = {'at': at, 'trading_day': account.day, 'state': outcome.status,
                      'known_quantity': checkpoint.product_quantity, 'pending_opens': state.pending_opens,
                      'pending_exits': state.discipline.pending_exits, 'resolved_opens': checkpoint.resolved_opens,
                      'resolved_exits': checkpoint.event.ledger.resolved_exits,
                      'ledger_equity': checkpoint.event.ledger.equity, 'ledger_day_start': account.day_start,
                      'original_daily_halt': state.discipline.rules.daily_halt_on,
                      'original_account_clear_pending': state.discipline.rules.account_clear_pending,
                      'newly_closed': [row.round_id for row in receipts], 'new_orders': [asdict(order) for order in orders]}
        if last_day != account.day or orders or receipts or before is not None:
            self.trace.append(projection)
        if last_day != account.day and (previous_quantity or previous_opens or previous_exits):
            self.carry_days.append({'from_day': last_day, 'quantity_before_first_minute': previous_quantity,
                                   'pending_opens_before_first_minute': previous_opens,
                                   'pending_exits_before_first_minute': previous_exits,
                                   'first_checkpoint': projection})
        self.chain.update(encoded(_wire(projection)))
        if self.restart_checkpoint is None and state.discipline.pending_exits:
            self.restart_checkpoint = {'steps': self.checkpoints, 'at': at, 'hash': self.chain.hexdigest(),
                'state_hash': digest(_wire(asdict(state))), 'pending_exits': state.discipline.pending_exits,
                'account_hash': digest(journal.projection(account))}

    def drive(self, batches):
        for at, group in batches:
            self.step(at, group)
        return self


def _identity(run):
    return _wire({'steps': run.checkpoints, 'hash': run.chain.hexdigest(),
                  'state_hash': digest(_wire(asdict(run.state))), 'account_hash': digest(journal.projection(run.account))})


def replay(*, verify_process=False, resume_at=None):
    report, chains, commands = _loads()
    run = Replay(report)
    groups = groupby(commands, _at)
    if resume_at is not None:
        run.drive(islice(groups, resume_at))
        prefix = _identity(run)
        return {'prefix': prefix, 'final': _identity(run.drive(groups))}
    run.drive(groups)
    final = journal.projection(run.account)
    if (final != report['final'] or digest(final) != report['account_projection_sha256']
            or (run.minutes, len(run.requests), len(run.rounds), len(run.account.fills)) != (14715, 11, 9, 22)
            or run.active_round is not None or run.state.pending_opens or run.state.discipline.pending_exits
            or set(run.requests) != set(run.candidates) or any(item['terminal'] is None for item in run.requests.values())
            or any(item['opening_review']['admissible_lot_ceiling'] is not None for item in run.requests.values())
            or any((row['round_id'], row['net'], row['fill_ids']) != (
                expected['open_intent_id'], D(expected['net']), tuple(fill['fill_id'] for fill in expected['fills']))
                for row, expected in zip(run.rounds, chains['trades'], strict=True))):
        raise ValueError('RISK17_ACCOUNT_PROJECTION_OR_ROUND_COVERAGE')
    prefix = run.restart_checkpoint
    if verify_process:
        # The fresh interpreter rebuilds the still-unresolved prefix and only
        # then consumes its continuation from the immutable journal.
        command = [sys.executable, '-B', '-m', 'scripts.research.subing_original_risk17', '--resume-at', str(prefix['steps'])]
        recovered = json.loads(subprocess.check_output(command, cwd=ROOT))
        if recovered != {'prefix': {k: prefix[k] for k in ('steps', 'hash', 'state_hash', 'account_hash')}, 'final': _identity(run)}:
            raise ValueError('RISK17_PROCESS_CHECKPOINT_DIVERGENCE')
    refs = {name: json.loads(sizing._verified(ROOT / name, sha)) for name, sha in REFERENCE.items()}
    context = {name: doc.get('policy', doc.get('mode')) for name, doc in refs.items()}
    checks = {'verified': verify_process, 'unresolved_restart_prefix': prefix}
    return _wire({'policy': risk.POLICY, 'scope': 'OPENED_AFTER_ANSWER_FOUR_LOT_SIMULATION_JM2605_ONLY',
        'source_sha256': sizing.PINNED, 'reference_sha256': REFERENCE, 'branch_identities': context,
        'code_sha256': {str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest()
                        for path in map(Path, (__file__, risk.__file__, discipline.__file__, capital.__file__, one_lot.__file__))},
        'original': {'daily_budget': None, 'streak_rule': None, 'technical_initial_stop': None, 'fixed_risk_budget': None,
                     'authorized_recovery': None, 'authorized_openings': 0},
        'scope_notes': {
            'opened_training': 'FOUR_LOT_SIMULATION_NO_AUTOMATIC_STOP_YIELD_OR_PERSONAL_RISK_EVIDENCE',
            'nov08_owner': 'SEPARATE_JM30_ONE_LOT_COUNT_BASIS_AND_BUDGETS; HISTORICAL JM2605 SHOWN AS ARITHMETIC_ONLY',
            'course_009': 'THREE_CONSECUTIVE_CERTIFIED_STOP_LOSSES; WHOLE_ROUND_NET_IS_NOT_STOP_CLASSIFICATION',
            'short15': 'GIVEN_15M_SHORT_AT_LATER_BREAK_OF_PRE_ENTRY_DAY_HIGH; NO_INITIAL_OPEN_PROOF',
            'protection16': 'GIVEN_15M_SHORT_ON_SMA21_CLASSROOM_COMPLETED_CROSS; NO_GENERAL_INITIAL_OPEN_PROOF',
            'capital16': 'OI_CF_EXAMPLES_AND_CONSTRAINT_REVIEW; NO_JM2605_TECHNICAL_STOP_OR_PERSONAL_CAPITAL',
        },
        'actual_account': {'projection_sha256': digest(final), 'historical_execution_policy': asdict(run.account.policy),
            'approved_original_capital_ceilings': 0, 'requests': len(run.requests), 'filled_rounds': len(run.rounds),
            'holdings_or_orders_carried_to_new_trading_day': run.carry_days,
            'opening_orders': dict(Counter(item['terminal']['status'] for item in run.requests.values())),
            'exit_order_unfilled_reasons': dict(Counter(order.reason for order in run.account.order_events
                                                       if order.status == 'UNFILLED'))},
        'checkpoints': {'count': run.checkpoints, 'status_counts': run.states, 'sha256': run.chain.hexdigest(),
                        'fresh_process': checks},
        'opened_requests': list(run.requests.values()), 'settled_rounds': run.rounds,
        'diagnostics': {'first_third_net_loss_in_four_lots': run.round_trigger, 'day_prefix_minima': run.day_diagnostics,
                        'account_threshold_enabled_only_for_actual_frozen_policy': True,
                        'course_three_stop_classifications': None}, 'trace': run.trace})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--resume-at', type=int)
    args = parser.parse_args()
    if args.resume_at is not None:
        print(json.dumps(replay(resume_at=args.resume_at), ensure_ascii=False))
        return
    body = encoded(replay(verify_process=True))
    OUTPUT.mkdir(parents=True, exist_ok=True)
    target = OUTPUT / 'report.json'
    if target.exists():
        if target.read_bytes() != body:
            raise ValueError('RISK17_EXISTING_ARTIFACT_DIVERGENCE')
    else:
        publish(target, body)
    print(f'{sha256(body).hexdigest()}  {target}')


if __name__ == '__main__':
    main()
