"""Completed-clock Original period review with restart-safe source deduplication."""

from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta

from .subing_original.decision import DecisionState
from .subing_original_period_review import Scope
from .subing_original_period_sequence import PeriodSequence, SequenceFact, StandingEvidence, evaluate_period_sequence


POLICY = 'subing_original_priority14_v2'
FREQUENCIES = frozenset({'5m', '15m', '30m', '60m', '1d'})
ROLES = frozenset({'EMA_SIDE', 'REVIEWED_DIRECTION', 'MACD_CROSS', 'INDEPENDENT_ENTRY', 'EXIT_ONLY'})


@dataclass(frozen=True, slots=True)
class Observation:
    frequency: str
    role: str
    side: str | None
    source_identity: str
    confirmed_at: datetime


@dataclass(frozen=True, slots=True)
class EndpointFinalization:
    """Authoritative upstream inventory after completing every period in the batch."""

    product: str
    contract: str
    segment: str
    bar_end: datetime
    trading_day: date
    finalized_at: datetime
    source_identity: str
    observations: tuple[Observation, ...]


@dataclass(frozen=True, slots=True)
class ClosedEndpoint:
    bar_end: datetime
    trading_day: date
    observations: tuple[Observation, ...]
    finalized_at: datetime
    finalization_source: str


@dataclass(frozen=True, slots=True)
class PriorityCursor:
    product: str
    contract: str
    segment: str
    closed: tuple[ClosedEndpoint, ...] = ()


@dataclass(frozen=True, slots=True)
class PriorityReview:
    cursor: PriorityCursor
    status: str
    sequence: PeriodSequence | None = None
    repeated_observations: int = 0


def _aware(timestamp):
    return isinstance(timestamp, datetime) and timestamp.utcoffset() is not None


def _observations(cursor, incoming, end, as_of, day):
    by_slot = {}
    sources = {}
    repeated = 0
    for item in incoming:
        fact = item.fact
        if ((fact.product, fact.contract, item.trading_day, fact.bar_end) != (cursor.product, cursor.contract, day, end)
                or not _aware(fact.confirmed_at) or not end <= fact.confirmed_at <= as_of or fact.completed is not True
                or fact.frequency not in FREQUENCIES or fact.role not in ROLES or fact.side not in (None, 'LONG', 'SHORT')
                or fact.side is None and fact.role not in ('EMA_SIDE', 'REVIEWED_DIRECTION')
                or not isinstance(fact.source_identity, str) or not fact.source_identity.strip()):
            raise ValueError('PRIORITY14_EVENT_IDENTITY')
        key = fact.frequency, fact.role
        source_key = fact.source_identity, fact.role
        prior = by_slot.get(key)
        if (prior is not None and prior != item) or sources.get(source_key, key) != key:
            raise ValueError('PRIORITY14_CONFLICTING_OBSERVATION')
        sources[source_key] = key
        repeated += int(prior is not None)
        if prior is None or (fact.confirmed_at, fact.source_identity) < (prior.fact.confirmed_at, prior.fact.source_identity):
            by_slot[key] = item
    return tuple(item for _, item in sorted(by_slot.items())), repeated


def observation(item: SequenceFact) -> Observation:
    fact = item.fact
    return Observation(fact.frequency, fact.role, fact.side, fact.source_identity, fact.confirmed_at)


def review_priority(cursor: PriorityCursor, state: DecisionState, *, segment: str,
                    incoming: tuple[SequenceFact, ...], background: tuple[SequenceFact, ...],
                    endpoint: datetime, as_of: datetime, trading_day: date, expected_frequency: frozenset[str],
                    prior_trading_day: date | None, expected_previous_endpoint: datetime | None = None,
                    finalization: EndpointFinalization | None = None,
                    prior_endpoints: tuple[tuple[datetime, str, datetime], ...] = (),
                    scope: Scope = 'UNSPECIFIED', standing: StandingEvidence | None = None) -> PriorityReview:
    """Apply period evidence only after the caller completes an authoritative endpoint batch.

    Replaying a consumed endpoint can never reissue an actionable review. Per-period
    completions are independent, even when their clock and direction coincide.
    """
    if ((cursor.product, cursor.contract, cursor.segment) != (state.product, state.contract, segment) or not segment
            or not _aware(endpoint) or not _aware(as_of) or endpoint > as_of or type(trading_day) is not date
            or state.as_of is not None and state.as_of > as_of
            or not expected_frequency or not expected_frequency <= FREQUENCIES):
        raise ValueError('PRIORITY14_SCOPE_OR_CLOCK')
    current, repeated = _observations(cursor, incoming, endpoint, as_of, trading_day)
    if {item.fact.frequency for item in current} - expected_frequency:
        raise ValueError('PRIORITY14_UNEXPECTED_PERIOD')
    if finalization is None:
        return PriorityReview(cursor, 'WAIT_ENDPOINT_FINALIZATION')
    if ((finalization.product, finalization.contract, finalization.segment, finalization.bar_end, finalization.trading_day)
            != (cursor.product, cursor.contract, cursor.segment, endpoint, trading_day)
            or not _aware(finalization.finalized_at) or finalization.finalized_at < endpoint
            or not isinstance(finalization.source_identity, str) or not finalization.source_identity.strip()):
        raise ValueError('PRIORITY14_FINALIZATION_IDENTITY')
    if finalization.finalized_at > as_of:
        return PriorityReview(cursor, 'WAIT_ENDPOINT_FINALIZATION')
    expected = {(o.frequency, o.role): o for o in finalization.observations}
    if (len(expected) != len(finalization.observations)
            or {o.frequency for o in expected.values() if o.role == 'EMA_SIDE'} != expected_frequency
            or any(o.frequency not in expected_frequency or o.role not in ROLES or o.side not in (None, 'LONG', 'SHORT')
                   or o.side is None and o.role not in ('EMA_SIDE', 'REVIEWED_DIRECTION')
                   or not isinstance(o.source_identity, str) or not o.source_identity.strip()
                   or not _aware(o.confirmed_at) or not endpoint <= o.confirmed_at <= finalization.finalized_at
                   for o in expected.values())):
        raise ValueError('PRIORITY14_FINALIZATION_CONTENT')
    facts = tuple(observation(item) for item in current)
    if any(expected.get((o.frequency, o.role)) != o for o in facts):
        raise ValueError('PRIORITY14_EVENT_NOT_FINALIZED')
    if len(facts) != len(expected):
        return PriorityReview(cursor, 'WAIT_INCOMPLETE_ENDPOINT')
    if cursor.closed and endpoint <= cursor.closed[-1].bar_end:
        previous = next((item for item in reversed(cursor.closed) if item.bar_end == endpoint), None)
        if (previous is None or previous.trading_day != trading_day
                or previous.observations != facts or previous.finalized_at != finalization.finalized_at
                or previous.finalization_source != finalization.source_identity):
            raise ValueError('PRIORITY14_CLOSED_ENDPOINT_CONFLICT')
        return PriorityReview(cursor, 'REPLAY_NO_CHANGE', repeated_observations=repeated + len(facts))
    if cursor.closed and trading_day < cursor.closed[-1].trading_day:
        raise ValueError('PRIORITY14_TRADING_DAY_REGRESSION')
    previous_endpoint = cursor.closed[-1].bar_end if cursor.closed else None
    if expected_previous_endpoint != previous_endpoint:
        raise ValueError('PRIORITY14_ENDPOINT_DISCONTINUITY')
    if state.as_of is not None and state.as_of >= endpoint:
        raise ValueError('PRIORITY14_STATE_AHEAD_OF_NEW_ENDPOINT')
    if any(not _aware(item.fact.confirmed_at) or item.fact.confirmed_at >= endpoint
           or item.fact.role not in ('EMA_SIDE', 'REVIEWED_DIRECTION') for item in background):
        raise ValueError('PRIORITY14_STRICT_PRIOR_BACKGROUND')

    # Calculation order must not turn a smaller-period event into the winner
    # merely because the lexical order of a completed cohort put it first.
    between = replace(state, as_of=endpoint - timedelta(microseconds=1))
    sequence = evaluate_period_sequence(between, (*background, *current), as_of=as_of, trading_day=trading_day,
                                        scope=scope, standing=standing, prior_trading_day=prior_trading_day,
                                        prior_endpoints=prior_endpoints)
    closed = ClosedEndpoint(endpoint, trading_day, facts, finalization.finalized_at, finalization.source_identity)
    return PriorityReview(replace(cursor, closed=(*cursor.closed, closed)), 'REVIEWED', sequence, repeated)
