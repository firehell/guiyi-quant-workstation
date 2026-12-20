"""Original lesson 015: opening chase and waiting discipline, never an entry permission."""
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, localcontext

from .subing_original.account import ExecutionMinute

POLICY = 'original_opening_chase_15m_evidence_v1'
MINUTE = timedelta(minutes=1)


@dataclass(frozen=True)
class Opening:
    start: datetime
    contract: str
    last: datetime | None = None
    turnover: Decimal = Decimal(0)
    units: Decimal = Decimal(0)
    invalid_since: datetime | None = None
    waiting: bool = False
    unresolved: bool = False
    breached_at: datetime | None = None
    trading_day: str | None = None
    multiplier: Decimal | None = None
    last_received: datetime | None = None


@dataclass(frozen=True)
class QualitativeEvidence:
    bar_source: str
    confirmed_at: datetime
    source: str
    weak_average: bool | None = None
    stable: bool | None = None


@dataclass(frozen=True)
class Check:
    state: Opening
    vwap: Decimal | None
    gap_pct: Decimal | None
    above_one_pct: bool | None
    non_rising: bool | None
    status: str
    valid_turnover: bool


def check(state: Opening, minute: ExecutionMinute, turnover: Decimal | None, *,
          evidence: QualitativeEvidence | None = None) -> Check:
    """Audit one verified session prefix. The caller certifies qualitative judgments separately."""
    bar = minute.execution.bar
    multiplier = minute.execution.facts.multiplier
    if (state.start.utcoffset() is None or bar.bar_end != (state.last or state.start) + MINUTE
            or bar.physical_contract != state.contract or bar.session_open_at != state.start
            or minute.execution.facts.physical_contract != state.contract
            or minute.execution.facts.trading_day != bar.trading_day
            or state.trading_day not in (None, str(bar.trading_day)) or state.multiplier not in (None, multiplier)
            or bar.frequency != '1m' or not minute.active_rank1 or not bar.observation_eligible
            or not bar.bar_end <= bar.confirmed_at <= minute.received_at or minute.facts_known_at > minute.received_at
            or not bar.source_identity or not multiplier.is_finite() or multiplier <= 0
            or not bar.volume.is_finite() or bar.volume < 0 or not 0 < bar.low <= bar.close <= bar.high
            or state.last_received is not None and minute.received_at <= state.last_received):
        raise ValueError('AVOID16_MINUTE_IDENTITY')
    weak_average = stable = None
    if evidence is not None:
        weak_average, stable = evidence.weak_average, evidence.stable
        if (not evidence.source.strip() or evidence.bar_source != bar.source_identity
                or evidence.confirmed_at != minute.received_at
                or any(x is not None and type(x) is not bool for x in (weak_average, stable))):
            raise ValueError('AVOID16_OBSERVATION_NOT_BOUND')
    with localcontext() as ctx:
        ctx.prec = 96
        volume = bar.volume * multiplier
        valid = (isinstance(turnover, Decimal) and turnover.is_finite()
                 and bar.low * volume <= turnover <= bar.high * volume)
        invalid = state.invalid_since or (None if valid else bar.bar_end)
        units = state.units + volume
        amount = state.turnover + (turnover if valid else Decimal(0))
        available = invalid is None and units > 0
        gap = (bar.close * units / amount - 1) * 100 if available else None
        vwap = amount / units if available else None
        high = bar.close * units * 100 >= amount * 101 if available and volume > 0 else None
        flat = amount * state.units <= state.turnover * units if available and state.units else None
    elapsed = bar.bar_end - state.start
    waiting, unresolved, breached = state.waiting, state.unresolved, state.breached_at
    if elapsed <= 15 * MINUTE and high is not False:
        if high is None or weak_average is None:
            unresolved = True
        elif weak_average:
            waiting, breached = True, breached or bar.bar_end
    if elapsed > 20 * MINUTE and stable is True and available and volume > 0:
        status = 'RECHECK_ONLY' if waiting or unresolved else 'NO_CHASE_RESTRICTION_OBSERVED'
        waiting = unresolved = False
    elif waiting:
        status = 'DO_NOT_CHASE_LONG'
    elif unresolved:
        status = 'WAIT_OPENING_EVIDENCE'
    else:
        status = 'NO_CHASE_RESTRICTION_OBSERVED'
    return Check(Opening(state.start, state.contract, bar.bar_end, amount, units, invalid, waiting,
                         unresolved, breached, str(bar.trading_day), multiplier, minute.received_at),
                 vwap, gap, high, flat, status, valid)
