"""Completed-bar entry observations and the isolated O5 comparison policy."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
import re
from typing import Literal

from guiyi_quant.indicators.subing_macd import cross_point


ORIGINAL_REVIEWED = 'original_reviewed_v3'
O5_JM_15M_LONG = 'o5_jm_15m_long_research_v1'
ORIGINAL_CONFIRMED_RANGE = 'original_confirmed_range_v1'
ORIGINAL_JM_15M_NEAR_ZERO = 'original_jm_15m_near_zero_review_v1'
ORIGINAL_JM_15M_CROSS_NEAR_ZERO = 'original_jm_15m_cross_near_zero_review_v2'
FREQUENCIES = frozenset({'5m', '15m', '30m', '60m', '1d'})
Outcome = Literal['OPEN', 'DO_NOT_OPEN', 'WAIT_CONFIRMATION']


@dataclass(frozen=True, slots=True)
class DailyBackground:
    contract: str
    trading_day: date
    bar_end: datetime
    confirmed_at: datetime
    close: Decimal | None
    ema21: Decimal | None
    source_identity: str


@dataclass(frozen=True, slots=True)
class EntryEnvironment:
    """A current-basis environment backed by a reviewed causal confirmation."""

    contract: str
    frequency: str
    bar_end: datetime
    confirmed_at: datetime
    state: str
    rule_version: str
    source_identity: str


@dataclass(frozen=True, slots=True)
class EntryNearZero:
    """A technical classification for the current bar without any order judgment."""

    contract: str
    frequency: str
    bar_end: datetime
    confirmed_at: datetime
    rule_version: str
    source_identity: str
    mode: Literal['CONTEMPORANEOUS', 'POST_HOC_CONTEXT_ASSUMPTION']
    cross_height: Decimal | None = None


@dataclass(frozen=True, slots=True)
class EntryObservation:
    product: str
    contract: str
    frequency: str
    trading_day: date
    bar_end: datetime
    confirmed_at: datetime
    source_identity: str
    cross: str | None = None
    dif: Decimal | None = None
    dea: Decimal | None = None
    volume: Decimal | None = None
    previous_volume: Decimal | None = None
    previous_bar_end: datetime | None = None
    previous_confirmed_at: datetime | None = None
    previous_source_identity: str | None = None
    prior_trading_day: date | None = None
    daily: DailyBackground | None = None
    close: Decimal | None = None
    ema21: Decimal | None = None
    completed: bool = True
    environment: EntryEnvironment | None = None
    near_zero: EntryNearZero | None = None
    previous_dif: Decimal | None = None
    previous_dea: Decimal | None = None


@dataclass(frozen=True, slots=True)
class EntryIntent:
    decision_id: str
    product: str
    contract: str
    side: str
    confirmed_at: datetime
    frequency: str
    bar_end: datetime
    trading_day: date


@dataclass(frozen=True, slots=True)
class EntryEvidence:
    clock_eligible: bool
    cross: str | None
    o5_both_lines_near_zero: bool | None
    previous_volume_ratio: Decimal | None
    o5_volume_satisfies: bool | None
    prior_daily_above_ema: bool | None
    current_above_ema: bool | None
    original_confirmed_range: bool | None
    original_near_zero: EntryNearZero | None
    original_golden_cross_height: Decimal | None = None
    original_golden_cross_distance: Decimal | None = None


@dataclass(frozen=True, slots=True)
class EntryDecision:
    status: Outcome
    reasons: tuple[str, ...]
    policy: str
    evidence: EntryEvidence
    intent: EntryIntent | None = None


def _aware(value: datetime) -> bool:
    return isinstance(value, datetime) and value.utcoffset() is not None


def _source(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _between_clock(value, bar_end, decision_at):
    return _aware(value) and bar_end <= value < decision_at


def _check_observation(observation):
    o = observation
    if (not isinstance(o.product, str) or not re.fullmatch(r'[a-z]{1,3}', o.product)
            or not isinstance(o.contract, str) or not re.fullmatch(rf'{o.product.upper()}[0-9]{{3,4}}', o.contract)
            or o.frequency not in FREQUENCIES or type(o.trading_day) is not date
            or not _aware(o.bar_end) or not _aware(o.confirmed_at) or o.confirmed_at < o.bar_end
            or type(o.completed) is not bool):
        raise ValueError('ORIGINAL_ENTRY_OBSERVATION_IDENTITY_INVALID')
    if o.cross not in (None, 'UNKNOWN', 'NONE', 'GOLDEN', 'DEATH'):
        raise ValueError('ORIGINAL_ENTRY_CROSS_INVALID')
    signed = (o.dif, o.dea, o.previous_dif, o.previous_dea, o.near_zero.cross_height if o.near_zero else None)
    quantities = (o.volume, o.previous_volume)
    prices = (o.close, o.ema21, *((o.daily.close, o.daily.ema21) if o.daily else ()))
    for value in (*signed, *quantities, *prices):
        if value is not None and (not isinstance(value, Decimal) or not value.is_finite()):
            raise ValueError('ORIGINAL_ENTRY_NUMERIC_FACT_INVALID')
    if any(value is not None and value < 0 for value in quantities) or any(
            value is not None and value <= 0 for value in prices):
        raise ValueError('ORIGINAL_ENTRY_NUMERIC_FACT_INVALID')


def _evidence(observation: EntryObservation) -> EntryEvidence:
    o = observation
    known = o.completed and _source(o.source_identity)
    if not known:
        return EntryEvidence(False, None, None, None, None, None, None, None, None)
    if o.cross in ('GOLDEN', 'DEATH') and o.dif is not None and o.dea is not None and (
            o.dif <= o.dea if o.cross == 'GOLDEN' else o.dif >= o.dea):
        raise ValueError('ORIGINAL_ENTRY_CROSS_LINE_CONFLICT')
    in_scope = o.product == 'jm' and o.frequency == '15m'
    near = (abs(o.dif) <= 10 and abs(o.dea) <= 10) if in_scope and o.dif is not None and o.dea is not None else None
    previous_known = (_source(o.previous_source_identity) and _aware(o.previous_bar_end) and o.previous_bar_end < o.bar_end
                      and _between_clock(o.previous_confirmed_at, o.previous_bar_end, o.confirmed_at))
    height = None
    if in_scope and previous_known and all(value is not None for value in (o.previous_dif, o.previous_dea, o.dif, o.dea)):
        point = cross_point((o.previous_dif, o.previous_dea), o.dif, o.dea)
        if point.cross != 'UNKNOWN' and o.cross not in (None, 'UNKNOWN', point.cross):
            raise ValueError('ORIGINAL_ENTRY_CROSS_PREFIX_CONFLICT')
        if point.cross == 'GOLDEN':
            height = Decimal(str(point.height))
    volume_known = previous_known and o.previous_volume is not None and o.previous_volume > 0 and o.volume is not None
    ratio = o.volume/o.previous_volume if volume_known else None
    volume_satisfies = o.volume >= Decimal('2.5')*o.previous_volume if in_scope and volume_known else None
    d = o.daily
    daily_known = (d is not None and d.contract == o.contract and _source(d.source_identity)
                   and type(o.prior_trading_day) is date and d.trading_day == o.prior_trading_day < o.trading_day
                   and _aware(d.bar_end) and d.bar_end < o.bar_end
                   and _between_clock(d.confirmed_at, d.bar_end, o.confirmed_at)
                   and d.close is not None and d.ema21 is not None)
    background = d.close > d.ema21 if daily_known else None
    local = o.close > o.ema21 if o.close is not None and o.ema21 is not None else None
    env = o.environment
    range_known = (env is not None and env.contract == o.contract and env.frequency == o.frequency
                   and env.rule_version == ORIGINAL_CONFIRMED_RANGE and _source(env.source_identity)
                   and env.state in ('CONFIRMED_RANGE', 'CONFIRMED_NON_RANGE')
                   and _aware(env.bar_end) and env.bar_end == o.bar_end
                   and _aware(env.confirmed_at) and env.bar_end <= env.confirmed_at <= o.confirmed_at)
    ranging = env.state == 'CONFIRMED_RANGE' if range_known else None
    reviewed = o.near_zero
    near_known = (in_scope and reviewed is not None and reviewed.contract == o.contract
                  and reviewed.frequency == o.frequency and reviewed.bar_end == o.bar_end
                  and _aware(reviewed.bar_end) and _aware(reviewed.confirmed_at)
                  and reviewed.bar_end <= reviewed.confirmed_at <= o.confirmed_at
                  and _source(reviewed.source_identity)
                  and (reviewed.rule_version == ORIGINAL_JM_15M_CROSS_NEAR_ZERO
                       and reviewed.mode == 'CONTEMPORANEOUS' and height is not None and reviewed.cross_height == height
                       or reviewed.rule_version == ORIGINAL_JM_15M_NEAR_ZERO
                       and reviewed.mode == 'POST_HOC_CONTEXT_ASSUMPTION' and reviewed.cross_height is None))
    return EntryEvidence(True, o.cross, near, ratio, volume_satisfies, background, local, ranging,
                         reviewed if near_known else None, height, abs(height) if height is not None else None)


def _long_intent(o: EntryObservation, policy: str, evidence: EntryEvidence, reason: str) -> EntryDecision:
    identity = f'{policy}:{o.contract}:{o.frequency}:{o.bar_end.astimezone(UTC).isoformat()}:LONG'
    intent = EntryIntent(identity, o.product, o.contract, 'LONG', o.confirmed_at, o.frequency, o.bar_end, o.trading_day)
    return EntryDecision('OPEN', (reason,), policy, evidence, intent)


def evaluate_entry(observation: EntryObservation, policy: str = ORIGINAL_REVIEWED) -> EntryDecision:
    """Evaluate a certified observation without ingesting any case's human answer.

    Original excludes a range confirmed on the decision's own physical basis.
    Its reviewed JM 15m context uses an independent intersection classification.
    The explicit O5 option is a historical rule comparison for JM 15m long only.
    It produces an intent; sizing, pending order and fill remain separate.
    """
    if policy not in (ORIGINAL_REVIEWED, O5_JM_15M_LONG):
        raise ValueError('ORIGINAL_ENTRY_POLICY_UNKNOWN')
    _check_observation(observation)
    evidence = _evidence(observation)
    o = observation
    if not evidence.clock_eligible:
        return EntryDecision('WAIT_CONFIRMATION', ('COMPLETED_SOURCE_UNPROVEN',), policy, evidence)
    if policy == ORIGINAL_REVIEWED:
        if evidence.original_confirmed_range is True:
            return EntryDecision('DO_NOT_OPEN', ('ORIGINAL_CONFIRMED_RANGE_NO_NEW_ENTRY',), policy, evidence)
        if evidence.original_near_zero is None:
            return EntryDecision('WAIT_CONFIRMATION', ('ORIGINAL_ENTRY_RULE_UNCONFIRMED',), policy, evidence)
        if not (evidence.cross == 'GOLDEN' and o.dif is not None and o.dea is not None
                and evidence.prior_daily_above_ema is True and evidence.current_above_ema is True):
            return EntryDecision('WAIT_CONFIRMATION', ('ORIGINAL_JM_15M_CONTEXT_UNCONFIRMED',), policy, evidence)
        if evidence.previous_volume_ratio is None or o.volume < o.previous_volume:
            return EntryDecision('WAIT_CONFIRMATION', ('ORIGINAL_JM_15M_LOWER_OR_UNKNOWN_VOLUME_UNCONFIRMED',),
                                 policy, evidence)
        return _long_intent(o, policy, evidence, 'ORIGINAL_JM_15M_REVIEWED_CONTEXT')
    if (o.product, o.frequency) != ('jm', '15m'):
        return EntryDecision('WAIT_CONFIRMATION', ('O5_SCOPE_UNCONFIRMED',), policy, evidence)
    if evidence.cross in (None, 'UNKNOWN'):
        return EntryDecision('WAIT_CONFIRMATION', ('MACD_CROSS_UNAVAILABLE',), policy, evidence)
    if evidence.cross != 'GOLDEN':
        return EntryDecision('DO_NOT_OPEN', ('O5_NO_GOLDEN_CROSS',), policy, evidence)
    requirements = (
        (evidence.o5_both_lines_near_zero, 'O5_MACD_LINES', 'O5_LINES_OUTSIDE_NEAR_ZERO'),
        (evidence.o5_volume_satisfies, 'O5_PREVIOUS_VOLUME', 'O5_VOLUME_BELOW_THRESHOLD'),
        (evidence.prior_daily_above_ema, 'O5_PRIOR_DAILY_POSITION', 'O5_PRIOR_DAILY_NOT_ABOVE_EMA'),
    )
    missing = tuple(f'{name}_UNPROVEN' for value, name, _ in requirements if value is None)
    if missing:
        return EntryDecision('WAIT_CONFIRMATION', missing, policy, evidence)
    failed = tuple(reason for value, _, reason in requirements if value is False)
    if failed:
        return EntryDecision('DO_NOT_OPEN', failed, policy, evidence)
    return _long_intent(o, policy, evidence, 'O5_COMPARISON_INPUTS_MET')
