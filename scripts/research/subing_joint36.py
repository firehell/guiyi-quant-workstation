"""Replay frozen JM2605 long and short admissions through one research account."""

from collections import Counter
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original_entry33 import POLICY as REFERENCE_POLICY
from guiyi_quant.subing_original.account import MinuteBatch, SubmitOpenings
from scripts.research import subing_candidate35 as inputs
from scripts.research import subing_original_replay33 as longs
from scripts.research import subing_original_replay34 as shorts
from scripts.research.subing_original_risk32 import OpeningDisciplineReplay


POLICY = 'subing_original_joint36_confirmed_single_account_v1'
SIGNAL_HASH = '78626ab440b9359ff99bd3104b1f2dd02dba1e2b6c46a5580f6fd16cd932439e'
ALIGNED_HASH = 'dc55580b09aaa1f237e18bf4094570fb27d8c5bc4ee0348aae5cf384e14b4d53'
ALIGNED_POLICY = 'subing_candidate02_jm15_prior20_median_30m_60m_aligned_v1'
LISTING_ARCHIVE = inputs.warm.ARCHIVE
CONTRACT, TICK = longs.CONTRACT, longs.TICK
ledger = longs.ledger
OUTPUT = Path(__file__).resolve().parents[2] / 'output/subing-original-evidence-36/joint'
OPEN = {'LONG': 'OPEN_LONG', 'SHORT': 'OPEN_SHORT'}
NO_OPEN = frozenset(('WAIT_EVIDENCE', 'DO_NOT_OPEN', 'WAIT_OPENING_RANGE'))
ENTRY_POLICIES = {'base': REFERENCE_POLICY, 'candidate': inputs.candidate.POLICY, 'aligned': ALIGNED_POLICY}


def _choices(rows, key):
    if key not in ENTRY_POLICIES:
        raise ValueError('JOINT36_POLICY')
    rows = tuple(rows)
    if len(rows) != 71 or payload_hash(rows) != SIGNAL_HASH:
        raise ValueError('JOINT36_FROZEN_SIGNAL_DIGEST')
    if any(not isinstance(row[field], datetime) or row[field].utcoffset() is None
           for row in rows for field in ('at', 'last_reference')):
        raise ValueError('JOINT36_FROZEN_SIGNAL_CLOCK')
    if key == 'aligned':
        from scripts.research import subing_candidate36 as aligned

        proposals = tuple(aligned.signals())
        if aligned.POLICY != ALIGNED_POLICY or payload_hash(proposals) != ALIGNED_HASH:
            raise ValueError('JOINT36_ALIGNED_SIGNAL_DIGEST')
        for original, proposed in zip(rows, proposals, strict=True):
            facts = dict(proposed, candidate=original['candidate'])
            if original != facts or proposed['candidate'] not in NO_OPEN | {original['candidate']}:
                raise ValueError('JOINT36_ALIGNED_FROZEN_FACTS')
        rows = proposals
    chosen = 'candidate' if key == 'aligned' else key
    return tuple(dict(at=row['at'], side=row['side'], action=row[chosen], range_reason=row['range_reason'],
                      source=row['source'], last_reference=row['last_reference']) for row in rows)


class _Joint:
    def __init__(self, prepared, data, rows, key):
        if (len(rows), len(prepared[2]), len(prepared[6])) != (71, 14715, 43):
            raise ValueError('JOINT36_PHYSICAL_ARCHIVE_OR_POLICY')
        self._initialize(prepared, data, rows, key, longs._signal_tape(prepared), OpeningDisciplineReplay(data=data), POLICY)

    def _initialize(self, prepared, data, rows, key, signals, gate, policy, *, long_factory=longs._ConfirmedReplay):
        self.key = key
        self.rows = {row['at']: row for row in rows}
        self.digest = payload_hash(rows)
        self.signals = signals
        if (len(self.rows) != len(rows) or set(self.rows) != set(self.signals)
                or any((self.signals[at] == 'GOLDEN') != (row['side'] == 'LONG')
                       or row['side'] not in OPEN or row['action'] not in NO_OPEN | {OPEN[row['side']]}
                       or row['at'].utcoffset() is None or not row['last_reference'] < at or not row['source']
                       for at, row in self.rows.items())):
            raise ValueError('JOINT36_COMPLETED_SIGNAL_SCOPE')
        identity = f'{policy}:{key}:{self.digest}'
        self.long = long_factory(prepared, {row['at']: row['action'] for row in rows}, self.signals, identity)
        self.short = shorts.ShortReplay(data, (), label=key, opening_range=gate.work)
        if (data[-1] != prepared[1] or self.short.minutes != self.long.minutes
                or self.short.calendar != self.long.calendar or self.short.account.policy != self.long.account.policy):
            raise ValueError('JOINT36_PHYSICAL_ARCHIVE_OR_POLICY')
        self.short.engine.account = self.long.account
        self.account = self.long.account
        self.opening_gate = gate
        self.market_identity = prepared[1]
        self.candidates, self.pauses, self.market_minutes = [], [], 0
        self.peak = self.account.policy.initial_cash
        self.drawdown = D(0)
        self.drawdown_ratio = D(0)

    def _owned(self):
        book = self.account
        position, opening = book.positions.get(CONTRACT), book.pending_opens.get(CONTRACT)
        exit_ = book.pending_exits.get(CONTRACT)
        if (len(book.positions) != int(position is not None) or len(book.pending_opens) != int(opening is not None)
                or len(book.pending_exits) != int(exit_ is not None) or position is not None and opening is not None
                or exit_ is not None and (position is None or exit_.position_id != position.position_id)):
            raise ValueError('JOINT36_ACCOUNT_OWNERSHIP')
        return position, opening, exit_

    def _assert_strategy_ownership(self):
        position, opening, exit_ = self._owned()
        for side, state in (('LONG', self.long.state), ('SHORT', self.short.engine.state)):
            expected = position if position and position.side == side else None
            expected_open = opening if opening and opening.side == side else None
            actual_pending = state.pending_entry
            actual_exit = state.exit_state
            if (state.quantity != (expected.quantity if expected else 0)
                    or (actual_pending.decision_id if actual_pending else None) != (
                        expected_open.decision_id if expected_open else None)
                    or actual_pending is not None and actual_pending.side != side
                    or actual_exit is not None and (
                        expected is None or actual_exit.position_id != expected.position_id
                        or actual_exit.side != side or actual_exit.pending != exit_
                        or state.period != self.account.management_period(CONTRACT))):
                raise ValueError('JOINT36_STRATEGY_ACCOUNT_OWNERSHIP')

    def _short_clock_while_long(self, minute):
        engine = self.short.engine
        bar = minute.execution.bar
        if engine.frequency != '15m' or engine.state.quantity or engine.state.pending_entry:
            raise ValueError('JOINT36_IDLE_SHORT_MANAGER')
        if engine.clock.trading_day != bar.trading_day:
            engine.clock = self.short.clocks[bar.trading_day]['15m']
            engine.minutes = {}
        ordinal = len(engine.minutes)
        if (ordinal >= len(engine.clock.minute_ends) or engine.clock.minute_ends[ordinal] != bar.bar_end
                or self.short.index[bar.bar_end] != minute or not minute.active_rank1):
            raise ValueError('JOINT36_SHORT_HISTORY_CONTINUITY')
        engine.minutes[bar.bar_end] = minute

    def _advance(self, minute, before):
        position, opening, _ = before
        side = position.side if position else opening.side if opening else None
        if side == 'LONG':
            self.long._minute(minute)
            active = self.long.state.period.active_frequency if self.long.state.period else None
            at = minute.execution.bar.bar_end
            if active in self.long.market.get(at, {}):
                self.long._manage(minute, active, at)
            self._short_clock_while_long(minute)
        else:
            self.short.step(minute)
        self.market_minutes += 1
        self._assert_strategy_ownership()

    def _candidate(self, minute, row, before):
        after = self._owned()
        position, opening, exit_ = before
        current, intent, obligation = after
        at, side = row['at'], row['side']
        book = self.account
        event_count = len(book.order_events)
        candidate = dict(row, trading_day=minute.execution.bar.trading_day, confirmed_at=minute.received_at + TICK,
                         prior_side=position.side if position else None, prior_position_id=position.position_id if position else None,
                         prior_pending_side=opening.side if opening else None,
                         prior_exit_id=exit_.intent_id if exit_ else None, held_side=current.side if current else None,
                         held_quantity=current.quantity if current else 0, pending_side=intent.side if intent else None,
                         pending_exit_id=obligation.intent_id if obligation else None)
        self.candidates.append(candidate)
        if row['action'] != OPEN[side]:
            candidate['result'] = 'NO_ADMISSION'
        elif position and current is None:
            candidate['result'] = 'SAME_CLOCK_REENTRY_UNCONFIRMED'
        elif current or intent or obligation:
            candidate['result'] = 'EXISTING_POSITION_OR_OBLIGATION'
        elif opening:
            candidate['result'] = 'SAME_CLOCK_PENDING_TERMINAL'
        else:
            review = self.opening_gate.review(at, side=side, frequency='15m')
            if (review.reason != row['range_reason']
                    or review.reason not in ('P17_RANGE_EXIT_CONFIRMED', 'VWAP_STRENGTH_RECHECK')
                    or side == 'SHORT' and review.reason != 'P17_RANGE_EXIT_CONFIRMED'
                    or review.first_exit_at is not None and review.first_exit_at > at):
                raise ValueError('JOINT36_OPENING_PROOF')
            if side == 'LONG':
                self.long._entry(minute, at)
                candidate.update(self.long.candidates[-1])
            else:
                self.short._open(minute, row)
                candidate.update(self.short.candidates[-1])
        candidate['submission_events'] = len(book.order_events) - event_count
        if ('request_id' in candidate) != bool(candidate['submission_events']):
            raise ValueError('JOINT36_SIGNAL_SUBMISSION_IDENTITY')
        self._assert_strategy_ownership()

    def drive(self):
        book = self.account
        for minute in self.long.minutes:
            before = self._owned()
            halted = dict(book.risk.halted_products)
            at = minute.execution.bar.bar_end
            self._advance(minute, before)
            for product, day in book.risk.halted_products:
                if product not in halted:
                    closed = book.closed_rounds[-1]
                    if closed.closed_at != at or closed.trading_day != day:
                        raise ValueError('JOINT36_UNOWNED_P7_PAUSE')
                    self.pauses.append(dict(product=product, day=day, at=at, round_id=closed.round_id,
                                            closed_side=before[0].side, net=closed.gross - closed.fees))
            if at in self.rows:
                self._candidate(minute, self.rows[at], before)
            if book.unproven_marks:
                raise ValueError('JOINT36_UNPROVEN_MARK')
            equity = book.equity()
            self.peak = max(self.peak, equity)
            self.drawdown = max(self.drawdown, self.peak - equity)
            self.drawdown_ratio = max(self.drawdown_ratio, (self.peak - equity) / self.peak)
        return self


def _report(run):
    return _account_report(run, policy=POLICY, scope='JM2605_OPENED_43_DAY_ONE_ACCOUNT',
                           input_hash=SIGNAL_HASH, applied_hash=ALIGNED_HASH if run.key == 'aligned' else SIGNAL_HASH)


def _account_report(run, *, policy, scope, input_hash, applied_hash, entry_policy=None, long_policy=None):
    book = run.account
    commands = tuple(ledger.record(command) for command in book.tape)
    projection = ledger.projection(book)
    restored = ledger.restore(book.run_id, book.policy, commands, calendar=book.calendar)
    opening_orders = {
        order.decision_id: (index, order) for index, command in enumerate(book.tape)
        if isinstance(command, SubmitOpenings) for order in command.requests
    }
    requested = {row['request_id']: row for row in run.candidates if 'request_id' in row}
    if opening_orders.keys() != requested.keys():
        raise ValueError('JOINT36_OPENING_ORDER_PROJECTION')
    for identity, (_, order) in opening_orders.items():
        row = requested[identity]
        if (order.confirmed_at != row['at'] + TICK or order.side != row['side']
                or row['prior_side'] is not None or row['prior_pending_side'] is not None):
            raise ValueError('JOINT36_REQUEST_OWNERSHIP')
    fees = sum((fill.fee for fill in book.fills), D(0))
    start = book.policy.initial_cash
    side_by_round = {fill.decision_id: fill.side for fill in book.fills if fill.action == 'OPEN'}
    for fill in book.fills:
        if fill.action == 'OPEN' and (fill.decision_id not in opening_orders
                                      or fill.fill_at <= opening_orders[fill.decision_id][1].confirmed_at):
            raise ValueError('JOINT36_OPEN_FILL_BEFORE_CONFIRMATION')
    recoveries = []
    requested_at = {row['at']: key for key, row in requested.items()}
    for index, command in enumerate(book.tape):
        if not isinstance(command, shorts.risk.ReviewOpportunity):
            continue
        evidence = command.evidence
        row = run.rows[evidence.bar_end]
        identity = requested_at.get(evidence.bar_end)
        kept = book.reviews[(evidence.contract, evidence.bar_end, evidence.source_identity)][1]
        if kept and (identity is None or opening_orders[identity][0] <= index
                     or opening_orders[identity][1].confirmed_at != evidence.known_at):
            raise ValueError('JOINT36_RECOVERY_SUBMISSION_ORDER')
        if not evidence.bar_end < evidence.known_at == evidence.completion.observed_at:
            raise ValueError('JOINT36_RECOVERY_CLOCK')
        recoveries.append(dict(at=evidence.bar_end, side=row['side'], confirmed_at=evidence.known_at,
                               allowed=kept, request_id=identity, evidence=asdict(evidence)))
    minute_commands = (command for command in book.tape if isinstance(command, MinuteBatch))
    if (tuple(c.rows for c in minute_commands) != tuple((minute,) for minute in run.long.minutes)
            or list(run.rows) != [row['at'] for row in run.candidates]
            or ledger.projection(restored) != projection
            or book.cash != start + sum((f.gross - f.fee for f in book.fills), D(0))):
        raise ValueError('JOINT36_REPLAY_OWNERSHIP_OR_CASH')
    rounds = [dict(asdict(item), side=side_by_round[item.round_id]) for item in book.closed_rounds]
    pos, opening, exit_ = run._owned()
    return _wire(dict(
        policy=policy, input_signal_sha256=input_hash, listing_archive_sha256=LISTING_ARCHIVE,
        applied_signal_sha256=applied_hash,
        source_policies=dict(long=long_policy or longs.POLICY+'_confirmed_recovery34', short=shorts.POLICY,
                             execution=ledger.account.VERSION,
                             entry=entry_policy or ENTRY_POLICIES[run.key]),
        key=run.key, scope=scope, market_sha256=run.market_identity,
        action_sha256=run.digest, run_id=book.run_id, study_only=True, independent_score=None,
        restart_reconciled=True, account=projection, journal_sha256=payload_hash(commands),
        candidates=run.candidates, management={'LONG': run.long.management, 'SHORT': run.short.trace},
        handover_predecessors=run.long.handover_predecessors, transfers=run.short.transfers,
        time_exits=run.short.timing, pauses=run.pauses, recoveries=recoveries,
        day_loss_triggers=book.day_loss_triggers,
        fills=list(map(asdict, book.fills)), rounds=rounds,
        summary=dict(
            trading_days=len(run.long.calendar), physical_minutes=run.market_minutes,
            candidate_actions=Counter(row['action'] for row in run.candidates),
            outcomes=Counter(row['result'] for row in run.candidates if row['action'] in OPEN.values()),
            requests=len(requested), autonomous_entries=len(side_by_round), fills=len(book.fills),
            opens_by_side=Counter(side_by_round.values()), rounds=len(rounds),
            rounds_by_side=Counter(row['side'] for row in rounds),
            fees=fees, initial_equity=start, final_cash=book.cash, final_equity=book.equity(),
            final_equity_change=book.equity()-start, max_drawdown=run.drawdown, max_drawdown_ratio=run.drawdown_ratio,
            terminal_quantity=pos.quantity if pos else 0, terminal_side=pos.side if pos else None,
            terminal_pending_open=opening is not None, terminal_pending_exit=exit_ is not None,
        ),
    ))


def run(rows, *, key='base'):
    """Run one frozen admission version against its own single shared-direction account."""
    actions = _choices(rows, key)
    prepared = ledger.longs._prepared()
    data = shorts.archive.old.previous.archive._archive()
    return _report(_Joint(prepared, data, actions, key).drive())


def store(report):
    raw = json.dumps(report, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    path = OUTPUT / (sha256(raw).hexdigest() + '.json')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as handle:
            handle.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('JOINT36_OUTPUT_DRIFT')
    return path


if __name__ == '__main__':
    rows = inputs.signals()
    reports = {key: run(rows, key=key) for key in ('base', 'candidate', 'aligned')}
    print(store(dict(policy=POLICY, accounts=reports)))
    print(json.dumps({key: report['summary'] for key, report in reports.items()}, ensure_ascii=False))
