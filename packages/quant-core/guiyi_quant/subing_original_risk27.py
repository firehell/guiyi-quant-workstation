"""Research P9 protection on the verified active management period."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from . import subing_original_risk24 as previous
from .subing_original.account import _direction
from .subing_original.exits import ExitObligation
from .subing_original.holding import HoldingObservation, HandoverApproval, HoldingPeriod, evaluate_handover


VERSION = previous.VERSION + '_active_completed_p9_v1'
REASON = 'P9_MANAGEMENT_CLOSE_REACHED_INITIAL_PROTECTION'
TICK = timedelta(microseconds=1)
MINUTE = timedelta(minutes=1)
PERIODS = {'5m': 5, '15m': 15, '30m': 30, '60m': 60}
Basis = previous.Basis
InstrumentDay = previous.InstrumentDay


@dataclass(frozen=True, slots=True)
class ManagementClose:
    position_id: str
    contract: str
    frequency: str
    bar_end: datetime
    confirmed_at: datetime
    close: Decimal
    source_identity: str


@dataclass(frozen=True, slots=True)
class ManagementHandover:
    approval: HandoverApproval
    target: HoldingObservation


def _endpoint(windows, frequency, at):
    window = next((s for s in windows if s.start < at <= s.end), None)
    if window is None:
        return False
    if frequency == '1d':
        return at == windows[-1].end
    return frequency in PERIODS and (at == window.end or
                                     (at - window.start) % timedelta(minutes=PERIODS[frequency]) == timedelta(0))


def _eligible_endpoint(period, windows, at):
    if at <= period.active_since or not _endpoint(windows, period.active_frequency, at):
        return False
    if period.handover_evidence_id is None:
        return True
    frequency = period.active_frequency
    if frequency == '1d':
        start = windows[0].start
    else:
        window = next(s for s in windows if s.start < at <= s.end)
        unit = timedelta(minutes=PERIODS[frequency])
        start = window.start + ((at - window.start - TICK) // unit) * unit
    return start >= period.active_since - TICK


def _last_earlier_endpoint(windows, frequency, before):
    ends = []
    for window in windows:
        end = min(window.end, before - TICK)
        if end <= window.start:
            continue
        if end == window.end:
            ends.append(end)
            continue
        unit = timedelta(minutes=PERIODS[frequency])
        computed = window.start + ((end - window.start) // unit) * unit
        if computed > window.start:
            ends.append(computed)
    return max(ends, default=None)


class Account(previous.Account):
    """Keep the opening P6 price and the independent P7 account checks."""

    def __post_init__(self):
        super().__post_init__()
        self.management_closes = {}
        self.management_handovers = {}
        self.handover_commands = {}

    def management_period(self, contract):
        position = self.positions[contract]
        transfer = self.management_handovers.get(position.position_id)
        if transfer is not None:
            return transfer
        opening = self.round_legs[contract][0]
        basis = self.plans[position.position_id][0]
        return HoldingPeriod(basis.frequency, basis.frequency, opening.fill_at)

    def expects_management_close(self, contract):
        position = self.positions.get(contract)
        mark = self.marks.get(contract)
        if position is None or position.protective_stop is None or mark is None:
            return False
        bar = mark.execution.bar
        period = self.management_period(contract)
        existing = self.pending_exits.get(contract)
        return (bar.bar_end == self.last_at
                and not (existing and existing.action == 'CLEAR')
                and _eligible_endpoint(period, self._windows.get((contract, bar.trading_day), ()), bar.bar_end))

    def _minute_batch(self, rows):
        for key, position in self.positions.items():
            if self.expects_management_close(key) and (position.position_id, self.last_at) not in self.management_closes:
                raise ValueError('P9_REQUIRED_MANAGEMENT_CLOSE_MISSING')
        for item in rows:
            bar = item.execution.bar
            if bar.physical_contract in self.positions and (bar.physical_contract, bar.trading_day) not in self._windows:
                raise ValueError('P9_HELD_SESSION_PROOF_REQUIRED')
        super()._minute_batch(rows)

    def _protect(self, position, at, reason):
        if reason != 'RESEARCH_EXPLICIT_PRICE_STOP':
            super()._protect(position, at, reason)

    def apply(self, command):
        if isinstance(command, ManagementClose):
            if self._management_close(command):
                self._tape.append(command)
        elif isinstance(command, ManagementHandover):
            if self._handover(command):
                self._tape.append(command)
        else:
            super().apply(command)

    def _management_close(self, close):
        key = close.position_id, close.bar_end
        saved = self.management_closes.get(key)
        if saved is not None:
            if saved[0] != close:
                raise ValueError('P9_MANAGEMENT_CLOSE_CONFLICT')
            return False
        position = self.positions.get(close.contract)
        row = self.marks.get(close.contract)
        if (position is None or position.position_id != close.position_id or position.protective_stop is None
                or row is None or not row.execution.bar.observation_eligible
                or close.bar_end != self.last_at or close.bar_end != row.execution.bar.bar_end
                or close.bar_end.utcoffset() is None or close.confirmed_at.utcoffset() is None
                or not row.received_at <= close.confirmed_at <= close.bar_end + TICK
                or close.confirmed_at < self.last_command_at or type(close.close) is not Decimal
                or not close.close.is_finite() or close.close != row.execution.bar.close
                or not isinstance(close.source_identity, str) or not close.source_identity.strip()):
            raise ValueError('P9_CURRENT_PHYSICAL_CLOSE_REQUIRED')
        bar = row.execution.bar
        period = self.management_period(close.contract)
        if (close.frequency != period.active_frequency
                or not _eligible_endpoint(period, self._windows.get((close.contract, bar.trading_day), ()), close.bar_end)):
            raise ValueError('P9_ACTIVE_MANAGEMENT_ENDPOINT_REQUIRED')
        obligation = None
        pending = self.pending_exits.get(close.contract)
        if pending is not None and pending.action == 'CLEAR':
            result = 'EXISTING_CLEAR_PRESERVED'
        elif _direction(position.side) * (close.close - position.protective_stop) <= 0:
            obligation = ExitObligation(f'{position.position_id}:{REASON}:{close.bar_end.isoformat()}',
                                        position.position_id, close.contract, 'CLEAR', position.quantity, position.quantity,
                                        close.confirmed_at, (REASON,), (VERSION, close.source_identity))
            self._submit_exit(obligation)
            result = 'CLEAR_QUEUED'
        else:
            result = 'MANAGEMENT_CLOSE_NOT_AT_PROTECTION'
        self.last_command_at = close.confirmed_at
        self.management_closes[key] = close, result, obligation
        return True

    def _handover(self, command):
        approval, target = command.approval, command.target
        key = approval.position_id, approval.known_at
        saved = self.handover_commands.get(key)
        if saved is not None:
            if saved != command:
                raise ValueError('P9_MANAGEMENT_HANDOVER_CONFLICT')
            return False
        position = self.positions.get(approval.contract)
        if position is None or position.position_id != approval.position_id:
            raise ValueError('P9_HANDOVER_POSITION')
        period = self.management_period(approval.contract)
        at = approval.known_at
        checked = self.management_closes.get((position.position_id, self.last_at))
        row = self.marks[approval.contract]
        gross = sum((row.execution.bar.close - lot.price) * _direction(position.side) * lot.quantity
                    * row.execution.facts.multiplier for lot in position.lots)
        schedules = tuple(sessions for (contract, _), sessions in self._windows.items()
                          if contract == approval.contract)
        if target.frequency == '1d':
            latest = max((s[-1].end for s in schedules if s[-1].end < self.last_at), default=None)
        else:
            latest = _last_earlier_endpoint(tuple(window for sessions in schedules for window in sessions),
                                            target.frequency, self.last_at)
        if (checked is None or checked[0].confirmed_at != at or at != self.last_command_at
                or latest is None or target.bar_end != latest):
            raise ValueError('P9_HANDOVER_CLOCK_UNPROVEN')
        result = evaluate_handover(
            period, position_id=position.position_id, product=position.product, contract=position.contract,
            at=at, target=target, gross_floating=gross, approval=approval,
            earlier_exit_due=approval.contract in self.pending_exits)
        if result.status != 'HANDOVER':
            raise ValueError('P9_HANDOVER_UNPROVEN')
        self.management_handovers[position.position_id] = result.period
        self.handover_commands[key] = command
        return True


@dataclass(frozen=True, slots=True)
class DurationPoint:
    end: datetime
    gross_remaining: Decimal
    net_round_mark: Decimal | None


def duration_branches(frequency, points):
    """Compare duration and known P&L interpretations without selecting an exit."""
    if (any(pt.end.utcoffset() is None or type(pt.gross_remaining) is not Decimal
            or not pt.gross_remaining.is_finite() or pt.net_round_mark is not None and (
                type(pt.net_round_mark) is not Decimal or not pt.net_round_mark.is_finite()) for pt in points)
            or any(a.end >= b.end for a, b in zip(points, points[1:]))):
        raise ValueError('P8_COMPLETED_DURATION_ORDER')
    horizon = {'60m': 6, '1d': 3}.get(frequency)
    if horizon is None or len(points) < horizon:
        return dict(status='WAIT_DURATION', completed=len(points), required=horizon)
    tail = points[-horizon:]
    tests = {}
    for value in ('gross_remaining', 'net_round_mark'):
        values = [getattr(p, value) for p in tail]
        negative = frequency == '60m'
        def losing(amount):
            return amount < 0 if negative else amount <= 0

        tests[value] = dict(current=None if values[-1] is None else losing(values[-1]),
                            every=None if any(amount is None for amount in values)
                            else all(losing(amount) for amount in values))
    return dict(status='COMPARE_PNL_BASES', completed=len(points), required=horizon, branches=tests)


def opening_range(session, rows, *, as_of):
    """Build the first 15 minutes only from completed physical-session facts."""
    cutoff = session.start + 15 * MINUTE
    if (as_of.utcoffset() is None or not session.source_identity or session.known_at > as_of
            or session.end < cutoff or as_of < cutoff):
        return None
    if len(rows) != 15:
        return None
    contract = rows[0].execution.bar.physical_contract
    for index, row in enumerate(rows, 1):
        bar = row.execution.bar
        if (bar.physical_contract != contract or bar.trading_day != session.trading_day
                or bar.session_open_at != session.start or bar.bar_end != session.start + index * MINUTE
                or not row.active_rank1 or not bar.observation_eligible or not bar.source_identity
                or not bar.bar_end <= row.received_at <= as_of or bar.confirmed_at > as_of):
            return None
    return min(row.execution.bar.low for row in rows), max(row.execution.bar.high for row in rows)


def range_assessment(session, rows, *, as_of):
    """Compare actual subsequent OHLC against the completed opening range."""
    region = opening_range(session, rows[:15], as_of=as_of)
    if region is None:
        return dict(status='WAIT_OPENING_RANGE', checked=0)
    lower, upper = region
    final = min(as_of, session.end)
    start = session.start + 15 * MINUTE
    count = (final - start) // MINUTE
    actual = rows[15:]
    contract = rows[0].execution.bar.physical_contract
    if len(actual) != count:
        return dict(status='WAIT_CONTIGUOUS_POST_OPEN_MINUTES', checked=0, lower=lower, upper=upper)
    first_exit = None
    for index, row in enumerate(actual, 1):
        b = row.execution.bar
        if ((b.physical_contract, b.trading_day, b.session_open_at, b.bar_end)
                != (contract, session.trading_day, session.start, start + index * MINUTE)
                or not row.active_rank1 or not b.observation_eligible or not b.source_identity
                or not b.bar_end <= row.received_at <= as_of or b.confirmed_at > as_of):
            return dict(status='WAIT_CONTIGUOUS_POST_OPEN_MINUTES', checked=0, lower=lower, upper=upper)
        if first_exit is None and (b.low < lower or b.high > upper):
            first_exit = b.bar_end
    status = 'LEFT_OPENING_RANGE' if first_exit else 'INSIDE_SO_FAR' if actual else 'WAIT_LATER_COMPLETED_MINUTES'
    return dict(status=status, checked=count, lower=lower, upper=upper, first_exit=first_exit)
