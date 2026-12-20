"""Evidence-bounded simultaneous opportunity and funding review for Original research."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from .subing_original_feature_review_v2 import CrossChartFacts


POLICY = 'subing_original_simultaneous_priority_v2'
_FREQUENCY_ORDER = ('5m', '15m', '30m', '60m', '1d')


@dataclass(frozen=True, slots=True)
class HigherDirection:
    contract: str
    frequency: str
    bar_end: datetime
    confirmed_at: datetime
    source_identity: str
    direction: Literal['UP', 'DOWN', 'NEUTRAL']


@dataclass(frozen=True, slots=True)
class Funding:
    capital: Decimal
    risk: Decimal
    currency: str
    known_at: datetime
    source_identity: str


@dataclass(frozen=True, slots=True)
class Opportunity:
    opportunity_id: str
    frame: CrossChartFacts
    higher: HigherDirection | None
    required: Funding


@dataclass(frozen=True, slots=True)
class ReviewedOrder:
    """A contemporaneous per-batch order reviewed using intersection, volume and risk facts."""

    opportunity_ids: tuple[str, ...]
    reviewed_at: datetime
    source_identity: str
    comparison_basis: str


@dataclass(frozen=True, slots=True)
class PriorityResult:
    opportunity_id: str
    higher_support: bool | None
    status: Literal['FUNDS_AVAILABLE', 'SKIP_INSUFFICIENT_FUNDS', 'WAIT_EVIDENCE']
    reason: str


def _funding_known(funding: Funding, *, currency: str, as_of: datetime) -> bool:
    return (
        bool(currency.strip()) and funding.currency == currency and bool(funding.source_identity.strip())
        and funding.known_at.utcoffset() is not None and funding.known_at <= as_of
        and all(isinstance(value, Decimal) and value.is_finite() and value >= 0
                for value in (funding.capital, funding.risk))
    )


def _higher_support(opportunity: Opportunity) -> bool | None:
    higher, frame = opportunity.higher, opportunity.frame
    if (higher is None or higher.contract != frame.contract or not higher.source_identity.strip()
            or higher.direction not in ('UP', 'DOWN', 'NEUTRAL') or higher.frequency not in _FREQUENCY_ORDER
            or higher.bar_end.utcoffset() is None or higher.confirmed_at.utcoffset() is None
            or not higher.bar_end <= higher.confirmed_at < frame.confirmed_at or higher.bar_end >= frame.bar_end
            or _FREQUENCY_ORDER.index(higher.frequency) <= _FREQUENCY_ORDER.index(frame.scope.frequency)):
        return None
    return higher.direction == ('UP' if frame.scope.side == 'LONG' else 'DOWN')


def evaluate_priority(
    opportunities: tuple[Opportunity, ...],
    available: Funding,
    *,
    as_of: datetime,
    reviewed_order: ReviewedOrder | None = None,
) -> tuple[PriorityResult, ...]:
    """Give known higher-direction support precedence and leave unresolved funding ties pending."""
    if not opportunities:
        return ()
    signal_at = opportunities[0].frame.confirmed_at
    if (as_of.utcoffset() is None or any(
        not item.opportunity_id.strip() or item.frame.confirmed_at.utcoffset() is None
        or item.frame.confirmed_at != signal_at or item.frame.confirmed_at > as_of
        or item.frame.scope.frequency not in _FREQUENCY_ORDER or item.frame.scope.side not in ('LONG', 'SHORT')
        for item in opportunities
    )):
        raise ValueError('ORIGINAL_PRIORITY_NOT_SIMULTANEOUS')
    by_id = {item.opportunity_id: item for item in opportunities}
    if len(by_id) != len(opportunities):
        raise ValueError('ORIGINAL_PRIORITY_DUPLICATE_IDENTITY')
    supports = {item.opportunity_id: _higher_support(item) for item in opportunities}
    currency = available.currency
    if (not _funding_known(available, currency=currency, as_of=as_of)
            or any(value is None for value in supports.values())
            or not all(_funding_known(item.required, currency=currency, as_of=as_of) for item in opportunities)):
        return tuple(PriorityResult(key, supports[key], 'WAIT_EVIDENCE', 'HIGHER_OR_FUNDING_FACTS_UNPROVEN')
                     for key in sorted(by_id))

    groups = [tuple(sorted(key for key, support in supports.items() if support == value)) for value in (True, False)]
    if reviewed_order is not None:
        order = reviewed_order.opportunity_ids
        if (len(order) != len(by_id) or set(order) != set(by_id)
                or reviewed_order.reviewed_at.utcoffset() is None
                or not signal_at <= reviewed_order.reviewed_at <= as_of
                or not reviewed_order.source_identity.strip() or not reviewed_order.comparison_basis.strip()
                or set(order[:len(groups[0])]) != set(groups[0])
                or any(by_id[key].frame.height_over_close is None or by_id[key].frame.volume_ratio is None
                       for group in groups if len(group) > 1 for key in group)):
            raise ValueError('ORIGINAL_PRIORITY_REVIEW_UNPROVEN')
        groups = [(key,) for key in order]

    capital, risk = available.capital, available.risk
    result = []
    earlier_tie = False
    for group in groups:
        group_capital = sum((by_id[key].required.capital for key in group), Decimal(0))
        group_risk = sum((by_id[key].required.risk for key in group), Decimal(0))
        if earlier_tie:
            status, reason = 'WAIT_EVIDENCE', 'EARLIER_PRIORITY_UNRESOLVED'
        elif group_capital <= capital and group_risk <= risk:
            status, reason = 'FUNDS_AVAILABLE', 'GROUP_FITS_WITHOUT_TIEBREAK'
            capital -= group_capital
            risk -= group_risk
        elif len(group) > 1:
            status, reason = 'WAIT_EVIDENCE', 'PEER_ORDER_UNCONFIRMED'
            earlier_tie = True
        else:
            status, reason = 'SKIP_INSUFFICIENT_FUNDS', 'CAPITAL_OR_RISK_CAPACITY'
        result.extend(PriorityResult(key, supports[key], status, reason) for key in group)
    return tuple(result)
