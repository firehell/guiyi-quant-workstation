"""Chronological, evidence-only Original portfolio entry review."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import re

from .subing_original.entry import EntryObservation
from .subing_original_feature_review_v2 import ChartScope, CrossChartFacts
from .subing_original_learned_entry import (
    FrozenEntryModel, LearnedEntryDecision, evaluate_learned_entry, market_entry_factors,
)
from .subing_original_short_entry import ShortEntryDecision, evaluate_short_entry
from .trading_universe import TRADING_PRODUCTS


POLICY = 'subing_original_shared_entry_evidence_v1'
FREQUENCIES = ('30m', '60m', '1d')
_STRICT_SHORT_SCOPES = frozenset((
    ChartScope('jm', '30m', 'SHORT'), ChartScope('jm', '60m', 'SHORT'), ChartScope('sa', '30m', 'SHORT'),
))
_PHYSICAL = re.compile(r'([A-Z]+)[0-9]{1,2}(?:0[1-9]|1[0-2])')


@dataclass(frozen=True, slots=True)
class CrossEvent:
    event_id: str
    scope: ChartScope
    contract: str
    trading_day: date
    confirmed_at: datetime
    observation: EntryObservation | None
    archived_height: Decimal | None
    archived_volume_ratio: Decimal | None
    input_gaps: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class PortfolioEntryReview:
    event_id: str
    scope: ChartScope
    contract: str
    trading_day: date
    confirmed_at: datetime
    cross: CrossChartFacts | None
    learned: LearnedEntryDecision
    strict_short: ShortEntryDecision | None
    account_status: str
    account_reason: str
    input_gaps: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SameClockReview:
    confirmed_at: datetime
    events: tuple[PortfolioEntryReview, ...]
    ranking_status: str
    ranking_reason: str
    policy: str = POLICY


def _aware(at):
    return isinstance(at, datetime) and at.utcoffset() is not None


def evaluate_cross(model: FrozenEntryModel, event: CrossEvent) -> PortfolioEntryReview:
    """Call the existing classifiers at the close of a caller-certified physical observation.

    The adapter proves rank1, predecessor adjacency and its physical clock
    against the completed market source before constructing an event.
    """
    match = _PHYSICAL.fullmatch(event.contract) if isinstance(event.contract, str) else None
    scope, o = event.scope, event.observation
    if (
        match is None or match[1] != scope.product.upper() or scope.product not in TRADING_PRODUCTS
        or scope.frequency not in FREQUENCIES or scope.side not in ('LONG', 'SHORT')
        or not _aware(event.confirmed_at) or type(event.trading_day) is not date or not event.event_id.strip()
    ):
        raise ValueError('PORTFOLIO_ENTRY_EVENT_IDENTITY')
    if o is not None and (
        (o.product, o.contract, o.frequency, o.trading_day, o.confirmed_at, o.source_identity)
        != (scope.product, event.contract, scope.frequency, event.trading_day, event.confirmed_at, event.event_id)
        or o.near_zero is not None or o.environment is not None
        or o.previous_confirmed_at is not None and (
            not _aware(o.previous_confirmed_at) or o.previous_confirmed_at >= o.bar_end
        )
    ):
        raise ValueError('PORTFOLIO_ENTRY_MARKET_INPUT_IDENTITY')
    factors = market_entry_factors(o, as_of=event.confirmed_at) if o is not None else None
    cross = factors.cross if factors is not None else None
    if cross is not None and (cross.scope, cross.height_points, cross.volume_ratio) != (
        scope, event.archived_height, event.archived_volume_ratio,
    ):
        raise ValueError('PORTFOLIO_ENTRY_COMPLETED_CROSS_DRIFT')
    learned = evaluate_learned_entry(model, factors, as_of=event.confirmed_at)
    short = evaluate_short_entry(o, as_of=event.confirmed_at) if o is not None and scope in _STRICT_SHORT_SCOPES else None
    if learned.intent is not None or learned.counterfactual or short is not None and (
        short.intent is not None or short.mode != 'ORIGINAL_EVIDENCE'
    ):
        raise ValueError('PORTFOLIO_ENTRY_REQUIRES_PREDICTION_ONLY')
    gaps = event.input_gaps
    if cross is None:
        status, reason = 'WAIT_EVIDENCE', 'COMPLETED_PHYSICAL_CROSS_UNPROVEN'
    elif learned.status == 'DO_NOT_OPEN':
        status, reason = 'DO_NOT_OPEN', learned.reasons[0]
    elif learned.status == 'OBSERVE':
        status, reason = 'OBSERVE', learned.reasons[0]
    elif learned.status == 'OPEN':
        status, reason = 'WAIT_EVIDENCE', 'RETROSPECTIVE_OPEN_CLASSIFICATION_WITHOUT_AUTONOMOUS_INTENT'
    else:
        status, reason = 'WAIT_EVIDENCE', learned.reasons[0]
    return PortfolioEntryReview(
        event.event_id, scope, event.contract, event.trading_day, event.confirmed_at, cross, learned, short,
        status, reason, gaps,
    )


def evaluate_same_clock(model: FrozenEntryModel, events: tuple[CrossEvent, ...]) -> SameClockReview:
    """Review simultaneous facts without using serialization order as trade priority."""
    if not events:
        raise ValueError('PORTFOLIO_ENTRY_EMPTY_CLOCK')
    checkpoint = events[0].confirmed_at
    day = events[0].trading_day
    if (
        any((event.confirmed_at, event.trading_day) != (checkpoint, day) for event in events)
        or len({event.event_id for event in events}) != len(events)
        or len({(event.scope.product, event.scope.frequency) for event in events}) != len(events)
    ):
        raise ValueError('PORTFOLIO_ENTRY_SAME_CLOCK_IDENTITY')
    records = tuple(evaluate_cross(model, event) for event in sorted(events, key=lambda event: event.event_id))
    return SameClockReview(checkpoint, records, 'NOT_REACHED', 'NO_AUTONOMOUS_ENTRY_INTENTS_TO_RANK')
