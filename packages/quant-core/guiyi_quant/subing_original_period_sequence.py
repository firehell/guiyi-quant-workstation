"""Describe Original period roles and research conflicts without creating trade intents."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Literal

from .subing_original.decision import DecisionState
from .subing_original.holding import JM_LONG_15M_HANDOVER, PERIODS
from .subing_original_jm_research_v3 import HANDOVER_30M, HANDOVER_60M
from .subing_original_period_review import PeriodFact, PeriodReview, Scope, evaluate_period_entry


POLICY = 'subing_original_period_sequence_v1'
JM_SCOPE = 'JM_15M_LONG_SINGLE_POSITION'
DIRECTION = ('EMA_SIDE', 'REVIEWED_DIRECTION')
ROLES = (*DIRECTION, 'INDEPENDENT_ENTRY', 'EXIT_ONLY', 'MACD_CROSS')
CROSS_ACTION_SCOPE = (
    'C002_R01_CHOOSE_PERIOD_THEN_DIRECTION_AND_ENTRY_POINT',
    'C001_R02_DIRECTION_POINT_AND_VOLUME_HAVE_DISTINCT_ROLES',
    'C016_R02_HIGHER_DIRECTION_THEN_LOCAL_TIMING',
)
REVIEW01 = '29238d4138f7d81d39dc8389636533552ed9269df0bdb93a43b68b37b5a1eb3b'


@dataclass(frozen=True, slots=True)
class SequenceFact:
    fact: PeriodFact
    trading_day: date


@dataclass(frozen=True, slots=True)
class StandingEvidence:
    """Caller-verified local pattern, known when the independent entry was confirmed."""

    product: str
    contract: str
    frequency: str
    bar_end: datetime
    confirmed_at: datetime
    source_identity: str
    finding: Literal['ESTABLISHED_ABOVE_RISING_EMA', 'JUST_RECLAIMED']


@dataclass(frozen=True, slots=True)
class DirectionCheck:
    signal: PeriodFact
    frequency: str
    prior: PeriodFact | None
    relation: Literal['SUPPORTS', 'OPPOSES', 'NEUTRAL', 'UNPROVEN']
    co_completed: tuple[PeriodFact, ...] = ()
    disagreed_sources: tuple[PeriodFact, ...] = ()


@dataclass(frozen=True, slots=True)
class PeriodSequence:
    entry: PeriodReview
    management: str
    entry_frequency: str | None
    active_frequency: str | None
    comparisons: tuple[DirectionCheck, ...]
    crosses: tuple[PeriodFact, ...]
    lower_period_warnings: tuple[PeriodFact, ...]
    active_protection: tuple[PeriodFact, ...]
    conflicts: tuple[str, ...]
    repeated_observations: int
    evidence_ids: tuple[str, ...]
    policy: str = POLICY


def _aware(at):
    return isinstance(at, datetime) and at.utcoffset() is not None


def _facts(state, facts, as_of, day):
    unique = {}
    repeated = 0
    source_slots = {}
    for item in facts:
        f = item.fact
        if (
            (f.product, f.contract) != (state.product, state.contract)
            or f.frequency not in PERIODS or f.role not in ROLES or type(item.trading_day) is not date
            or not _aware(f.bar_end) or not _aware(f.confirmed_at) or f.confirmed_at < f.bar_end
            or not isinstance(f.source_identity, str) or not f.source_identity.strip()
            or type(f.completed) is not bool or f.side not in ('LONG', 'SHORT', None)
            or f.role not in DIRECTION and f.side is None
        ):
            raise ValueError('ORIGINAL_PERIOD_SEQUENCE_FACT_IDENTITY')
        if not f.completed or f.confirmed_at > as_of:
            continue
        if item.trading_day > day:
            raise ValueError('ORIGINAL_PERIOD_SEQUENCE_FUTURE_TRADING_DAY')
        slot = f.frequency, f.bar_end, f.role
        source = f.source_identity, f.role
        if source in source_slots and source_slots[source] != slot:
            raise ValueError('ORIGINAL_PERIOD_SEQUENCE_SOURCE_REUSED')
        source_slots[source] = slot
        prior = unique.get(slot)
        if prior is not None:
            if (prior.trading_day, prior.fact.side) != (item.trading_day, f.side):
                raise ValueError('ORIGINAL_PERIOD_SEQUENCE_FACT_CONFLICT')
            repeated += 1
        if prior is None or (f.confirmed_at, f.source_identity) < (prior.fact.confirmed_at, prior.fact.source_identity):
            unique[slot] = item
    return tuple(sorted(unique.values(), key=lambda item: (
        item.fact.confirmed_at, item.fact.bar_end, item.fact.frequency, item.fact.role,
    ))), repeated


def _direction_checks(facts, signals, prior_day, prior_endpoints):
    for signal in signals:
        for frequency in PERIODS[PERIODS.index(signal.frequency)+1:]:
            options = tuple(item for item in facts
                            if item.fact.frequency == frequency and item.fact.role in DIRECTION)
            older = [
                item.fact for item in options if item.fact.confirmed_at < signal.bar_end and (
                    item.trading_day == prior_day if frequency == '1d'
                    else item.fact.bar_end == prior_endpoints.get((signal.bar_end, frequency))
                )
            ]
            latest_at = max((fact.bar_end for fact in older), default=None)
            latest = tuple(fact for fact in older if fact.bar_end == latest_at)
            disagreed = latest if len({fact.side for fact in latest if fact.side is not None}) > 1 else ()
            prior = max(latest, key=lambda f: (f.side is not None, f.role == 'REVIEWED_DIRECTION'), default=None)
            if disagreed:
                prior = None
            co_completed = tuple(item.fact for item in options if item.fact.bar_end == signal.bar_end)
            relation = 'UNPROVEN' if prior is None else 'NEUTRAL' if prior.side is None else (
                'SUPPORTS' if prior.side == signal.side else 'OPPOSES'
            )
            yield DirectionCheck(signal, frequency, prior, relation, co_completed, disagreed)


def _conflicts(current, crosses, entries, comparisons):
    tags = []
    for group, name in ((crosses, 'CO_COMPLETED_CROSS'), (entries, 'INDEPENDENT_ENTRY')):
        endpoints = Counter(f.bar_end for f in group)
        for at, count in endpoints.items():
            if count > 1:
                opposed = len({f.side for f in group if f.bar_end == at}) > 1
                tags.append(f'{name}_OPPOSITE_SIDES' if opposed else f'{name}_SAME_SIDE')
        if name == 'INDEPENDENT_ENTRY' and len(endpoints) > 1:
            tags.append('INDEPENDENT_ENTRIES_FROM_MULTIPLE_ENDPOINTS')
    if any(item.relation == 'OPPOSES' for item in comparisons):
        tags.append('STRICT_PRIOR_UPPER_SIDE_OPPOSES')
    if any(item.disagreed_sources for item in comparisons):
        tags.append('REVIEWED_DIRECTION_AND_EMA_SIDE_DISAGREE')
    if any(item.relation == 'UNPROVEN' for item in comparisons):
        tags.append('UPPER_BACKGROUND_UNPROVEN')
    if any(item.co_completed for item in comparisons):
        tags.append('CO_COMPLETED_UPPER_CONTEXT_NOT_STRICT_PRIOR')
    if any(f.role == 'MACD_CROSS' and not any(
        (entry.frequency, entry.bar_end, entry.side) == (f.frequency, f.bar_end, f.side) for entry in entries
    ) for f in current):
        tags.append('MACD_CROSS_WITHOUT_INDEPENDENT_ENTRY')
    return tuple(dict.fromkeys(tags))


def _check_entry_context(entry, checks, standing, scope):
    signal = entry.entry_for_review
    valid_standing = standing is not None and (
        (standing.product, standing.contract, standing.frequency, standing.bar_end)
        == (signal.product, signal.contract, signal.frequency, signal.bar_end)
        and _aware(standing.confirmed_at) and signal.bar_end <= standing.confirmed_at <= signal.confirmed_at
        and isinstance(standing.source_identity, str) and standing.source_identity.strip()
        and standing.source_identity != signal.source_identity
        and standing.finding in ('ESTABLISHED_ABOVE_RISING_EMA', 'JUST_RECLAIMED')
    )
    evidence = ['O5-18', 'O5-19'] if scope == JM_SCOPE else []
    daily = next((check.relation for check in checks if check.frequency == '1d'), 'UNPROVEN')
    reason = None
    if scope == JM_SCOPE and daily in ('UNPROVEN', 'NEUTRAL'):
        reason = 'JM_PRIOR_TRADING_DAY_DIRECTION_UNPROVEN'
    elif any(check.disagreed_sources for check in checks) or any(
        check.relation == 'OPPOSES' for check in checks if check.frequency != '1d'
    ):
        reason = 'UNCONFIRMED_CROSS_PERIOD_PRIORITY'
    elif scope == JM_SCOPE and daily == 'OPPOSES':
        evidence.extend((f'{REVIEW01}:A5', f'{REVIEW01}:A6'))
        if valid_standing:
            evidence.append(standing.source_identity)
        if valid_standing and standing.finding == 'ESTABLISHED_ABOVE_RISING_EMA':
            return replace(entry, reasons=(*entry.reasons, 'REVIEWED_LOCAL_STANDING_PERMITS_RECHECK_ONLY')), evidence
        reason = ('JM_JUST_RECLAIMED_WAIT_FOR_CONFIRMATION' if valid_standing
                  else 'JM_WEAK_DAILY_REQUIRES_INDEPENDENT_STANDING_EVIDENCE')
    elif daily == 'OPPOSES':
        reason = 'UNCONFIRMED_CROSS_PERIOD_PRIORITY'
    if reason:
        return replace(entry, status='WAIT_EVIDENCE', entry_for_review=None, reasons=(*entry.reasons, reason)), evidence
    return entry, evidence


def evaluate_period_sequence(
    state: DecisionState, facts: tuple[SequenceFact, ...], *, as_of: datetime, trading_day: date,
    prior_trading_day: date | None = None, scope: Scope = 'UNSPECIFIED',
    standing: StandingEvidence | None = None,
    prior_endpoints: tuple[tuple[datetime, str, datetime], ...] = (),
) -> PeriodSequence:
    """Compare period roles with verified session predecessors keyed by signal end and period."""
    if (
        not _aware(as_of) or state.as_of is not None and state.as_of > as_of
        or type(trading_day) is not date or prior_trading_day is not None and (
            type(prior_trading_day) is not date or prior_trading_day >= trading_day)
        or scope not in ('UNSPECIFIED', 'COURSE_5M_15M_RESONANCE', JM_SCOPE)
        or scope == JM_SCOPE and state.product != 'jm'
    ):
        raise ValueError('ORIGINAL_PERIOD_SEQUENCE_SCOPE_OR_CLOCK')
    expected = {(signal_end, frequency): prior_end for signal_end, frequency, prior_end in prior_endpoints}
    if len(expected) != len(prior_endpoints) or any(
        not _aware(signal) or not _aware(prior) or prior >= signal or frequency not in PERIODS[:-1]
        for (signal, frequency), prior in expected.items()
    ):
        raise ValueError('ORIGINAL_PERIOD_SEQUENCE_EXPECTED_ENDPOINT')
    seen, repeated = _facts(state, facts, as_of, trading_day)
    current = tuple(item.fact for item in seen if item.trading_day == trading_day and (
        item.fact.confirmed_at == as_of if state.as_of is None else item.fact.confirmed_at > state.as_of
    ))
    entries = tuple(fact for fact in current if fact.role == 'INDEPENDENT_ENTRY')
    crosses = tuple(fact for fact in current if fact.role == 'MACD_CROSS')
    entry_keys = {(fact.frequency, fact.bar_end, fact.side) for fact in entries}
    distinct_crosses = tuple(fact for fact in crosses
                             if (fact.frequency, fact.bar_end, fact.side) not in entry_keys)
    comparisons = tuple(_direction_checks(seen, (*entries, *distinct_crosses), prior_trading_day, expected))
    conflicts = _conflicts(current, crosses, entries, comparisons)

    period = state.period
    active = period.active_frequency if period else None
    held = state.exit_state
    verified_jm_handover = (
        scope == JM_SCOPE and held is not None and held.side == 'LONG' and period.entry_frequency == '15m'
        and (active == '30m' and period.handover_evidence_id in (JM_LONG_15M_HANDOVER, HANDOVER_30M)
             or active == '60m' and period.handover_evidence_id == HANDOVER_60M)
    )
    protection = tuple(fact for fact in current if fact.role == 'EXIT_ONLY' and (
        period is not None and fact.frequency == active and fact.bar_end > period.active_since
    ))
    warnings = tuple(fact for fact in current if verified_jm_handover
                     and fact.role in ('MACD_CROSS', 'EXIT_ONLY') and PERIODS.index(fact.frequency) < PERIODS.index(active)
                     and fact.bar_end > period.active_since and (
                         fact.role == 'EXIT_ONLY' or fact.side != held.side
                     ))
    # The inherited course pair can refuse; for competing entries it may not rank a winner.
    exit_context = protection if held is not None else tuple(f for f in current if f.role == 'EXIT_ONLY')
    context = {fact for check in comparisons for fact in (check.prior, *check.co_completed) if fact is not None}
    context.update(fact for fact in current if fact.role == 'REVIEWED_DIRECTION')
    ordered_context = tuple(sorted(context, key=lambda f: (f.confirmed_at, f.frequency, f.role)))
    inputs = (*ordered_context, *entries, *exit_context)
    base_scope = 'UNSPECIFIED' if len(entries) > 1 and scope == 'COURSE_5M_15M_RESONANCE' else scope
    entry = evaluate_period_entry(state, inputs, as_of=as_of, scope=base_scope)
    evidence = list(CROSS_ACTION_SCOPE)
    if held is None:
        management = 'FLAT'
    elif entry.exit_obligation is not None:
        management = 'PRESERVE_EXIT_UNTIL_FILL'
        evidence.append('C016_R05')
    elif protection:
        management = 'ACTIVE_BASIS_PROTECTION_FOR_REVIEW'
        evidence.extend(('C012_R03', 'C012_R05'))
    elif warnings:
        management = 'LOWER_PERIOD_WARNING_ONLY'
        evidence.append(f'{REVIEW01}:T3')
    else:
        management = 'KEEP_EXISTING_BASIS'
        evidence.append('C012_R03')
    if entry.status == 'RECHECK_ENTRY':
        checks = tuple(check for check in comparisons if check.signal == entry.entry_for_review)
        entry, identifiers = _check_entry_context(entry, checks, standing, scope)
        evidence.extend(identifiers)
    if not entries and crosses and entry.status == 'WAIT_EVIDENCE':
        entry = replace(entry, reasons=(*entry.reasons, 'CROSS_IS_OBSERVATION_ONLY'))
    return PeriodSequence(entry, management, period.entry_frequency if period else None, active, comparisons,
                          crosses, warnings, protection, conflicts, repeated, tuple(dict.fromkeys(evidence)))
