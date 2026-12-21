"""Comparable state at a completed shared market clock, rebuilt from its prefix."""

from collections.abc import Mapping
from dataclasses import fields, is_dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from math import isfinite

from app.market_data.research_inputs import payload_hash
from guiyi_quant.subing_original.account import MinuteBatch
from scripts.research import subing_original_risk24 as journal


VERSION = 'subing_original_resume_state_v1'


def _native(value):
    if is_dataclass(value):
        return {field.name: _native(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, Decimal):
        if value.is_finite():
            return str(value)
    elif value is None or isinstance(value, (str, bool, int)):
        return value
    elif isinstance(value, float):
        if isfinite(value):
            return value
    elif isinstance(value, Mapping):
        if all(isinstance(key, (str, date)) for key in value):
            return {str(key): _native(value[key]) for key in sorted(value, key=str)}
    elif isinstance(value, (tuple, list)):
        return [_native(item) for item in value]
    elif isinstance(value, (set, frozenset)):
        if all(isinstance(item, str) for item in value):
            return sorted(value)
    raise ValueError('ORIGINAL_RESUME_STATE_UNSUPPORTED_VALUE')


def _digest(value):
    return payload_hash(_native(value))


def _summary(items):
    return dict(count=len(items), sha256=_digest(items))


def _record(command, clock):
    if isinstance(command, MinuteBatch):
        if clock is None or any(row.execution.bar.bar_end > clock for row in command.rows):
            raise ValueError('ORIGINAL_RESUME_FUTURE_JOURNAL_MARK')
        # A physical batch is simultaneous. Preserve ordering of commands and open
        # requests, but treat a permutation of the same market marks identically.
        rows = tuple(sorted(command.rows, key=lambda row: row.execution.bar.physical_contract))
        command = replace(command, rows=rows)
    return journal.record(command)


def _book(book, clock):
    if (getattr(book, '_current_rows', None) is not None or getattr(book, '_missing_current', None)
            or getattr(book, '_can_bind_day_start', False) or book._submission_gate is not None):
        raise ValueError('ORIGINAL_RESUME_INCOMPLETE_CLOCK')
    positions = {contract: dict(_native(position), quantity=position.quantity)
                 for contract, position in book.positions.items()}
    if any(clock is None or book.last_received_at is None or mark.execution.bar.bar_end > clock
           or mark.received_at > book.last_received_at
           for mark in book.marks.values()):
        raise ValueError('ORIGINAL_RESUME_FUTURE_ACCOUNT_MARK')
    marks = {contract: dict(bar_end=mark.execution.bar.bar_end, received_at=mark.received_at,
                            sha256=_digest(mark)) for contract, mark in book.marks.items()}
    sessions = [(contract, day, visible) for (contract, day), value in sorted(book._windows.items())
                if (visible := tuple(proof for proof in value if clock is not None and proof.known_at <= clock))]
    execution = dict(
        minute_count=book.minute_count, last_at=book.last_at, last_received_at=book.last_received_at,
        last_command_at=book.last_command_at, positions=positions, pending_opens=book.pending_opens,
        open_queue=list(book.pending_opens), pending_exits=book.pending_exits, working_exit_days=book.working_exit_days,
        rank1=book.rank1, marks=marks, unproven_marks=book.unproven_marks, visible_sessions=_summary(sessions),
        current_bases=book.bases, opening_plans=book.plans, acknowledged=_summary(book._seen),
    )
    risk = dict(
        state=book.risk, day=book.day, basis_day=book._day_start_day, day_start=book.day_start,
        day_start_known_at=book.day_start_known_at, day_halted=book.day_halted, clear_pending=book.clear_pending,
        day_loss_triggers=book.day_loss_triggers, daily_floating_losses=book.daily_floating_losses,
        largest_floating_loss=book.largest_floating_loss,
        recovery_reviews=_summary(tuple(sorted(book.reviews.items()))),
        open_round_legs=_summary(book.round_legs), closed_rounds=_summary(book.closed_rounds),
    )
    account = dict(run_id=book.run_id, policy=book.policy, valuation=book.valuation(), daily=book.daily,
                   fills=_summary(book.fills), order_events=_summary(book.order_events),
                   journal=_summary(tuple(_record(command, clock) for command in book.tape)))
    return dict(execution=execution, risk=risk, account=account)


def _series(key, tape, clock):
    product, contract, frequency = key
    if tape.frequency != frequency or (tape.structure is not None and tape.structure.identity[:3] != key):
        raise ValueError('ORIGINAL_RESUME_SERIES_IDENTITY')
    bars = tuple(tape.bars)
    ends = tuple(datetime.fromisoformat(row['bar_end']) for row in bars)
    structure = tape.structure
    if (any(end.utcoffset() is None for end in ends)
            or any(earlier >= later for earlier, later in zip(ends, ends[1:]))
            or clock is not None and (any(end > clock for end in ends)
                or structure is not None and structure.last_end is not None and structure.last_end > clock)):
        raise ValueError('ORIGINAL_RESUME_SERIES_CLOCK')
    kernel = tape.kernel
    return dict(product=product, contract=contract, frequency=frequency, prefix_sha256=tape.source,
                latest_bar_end=ends[-1] if ends else None, bar_window=_summary(bars), window_capacity=tape.bars.maxlen,
                kernel=dict(formula_version=kernel.formula_version, fast=kernel.fast, slow=kernel.slow,
                            signal=kernel.signal, ema_period=kernel.ema_period, seed=kernel.ema_seed_policy,
                            histogram_scale=kernel.histogram_scale, round_digits=kernel.round_digits),
                indicator=tape.indicator,
                structure=dict(last_end=structure.last_end, last_confirmed_at=structure.last_confirmed_at,
                               sha256=_digest(structure)) if structure is not None else None)


def snapshot(lanes, tapes):
    """Return canonical JSON state without retaining source rows or unreleased forecasts."""
    if set(lanes) != {'strict', 'conditional'} or not tapes or any(name != lane.lane for name, lane in lanes.items()):
        raise ValueError('ORIGINAL_RESUME_LANE_OR_SERIES_SET')
    clock = lanes['strict'].book.last_at
    if ((clock is not None and clock.utcoffset() is None)
            or any(lane.book.last_at != clock for lane in lanes.values())):
        raise ValueError('ORIGINAL_RESUME_LANE_CLOCK')
    return _native(dict(
        version=VERSION, clock=clock,
        lanes={name: dict(_book(lane.book, clock), holding=lane.states,
                          decisions=dict(initial=lane.initial, candidates=_summary(lane.candidates),
                                         management=_summary(lane.management), checkpoints=lane.checkpoints))
               for name, lane in lanes.items()},
        series=[_series(key, tape, clock) for key, tape in sorted(tapes.items())],
    ))
