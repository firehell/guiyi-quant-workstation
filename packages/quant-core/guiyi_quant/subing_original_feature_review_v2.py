"""Completed-bar chart facts and scoped reviews for Original research."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Literal

from .indicators.subing_macd import cross_point
from .subing_original.entry import EntryObservation, _check_observation, _source
from .subing_original.exits import ExitObservation


POLICY = 'subing_original_chart_review_v2'
Side = Literal['LONG', 'SHORT']
NearZeroLabel = Literal['NEAR', 'FAR']


@dataclass(frozen=True, slots=True)
class ChartScope:
    product: str
    frequency: str
    side: Side


@dataclass(frozen=True, slots=True)
class CrossChartFacts:
    scope: ChartScope
    contract: str
    bar_end: datetime
    confirmed_at: datetime
    signal_source: str
    previous_source: str
    height_points: Decimal
    close: Decimal | None
    height_over_close: Decimal | None
    volume_ratio: Decimal | None
    volume_relation: Literal['LOWER', 'EQUAL', 'HIGHER', 'ZERO_BASELINE', 'UNKNOWN']
    close_minus_ema21: Decimal | None


@dataclass(frozen=True, slots=True)
class CrossChartReview:
    facts: CrossChartFacts
    reviewed_at: datetime
    source_identity: str
    label: NearZeroLabel


def cross_chart_facts(observation: EntryObservation, *, as_of: datetime) -> CrossChartFacts | None:
    """Show opposite cross directions separately and preserve their own price and volume facts."""
    _check_observation(observation)
    o = observation
    if (as_of.utcoffset() is None or not o.completed or o.confirmed_at > as_of
            or not _source(o.source_identity) or not _source(o.previous_source_identity) or o.previous_bar_end is None
            or o.previous_confirmed_at is None or o.previous_bar_end.utcoffset() is None
            or o.previous_confirmed_at.utcoffset() is None or o.previous_bar_end >= o.bar_end
            or not o.previous_bar_end <= o.previous_confirmed_at < o.confirmed_at):
        return None
    if any(value is None for value in (o.previous_dif, o.previous_dea, o.dif, o.dea)):
        return None
    point = cross_point((o.previous_dif, o.previous_dea), o.dif, o.dea)
    if o.cross not in (None, 'UNKNOWN', point.cross):
        raise ValueError('ORIGINAL_CHART_CROSS_CONFLICT')
    if point.height is None:
        return None
    height = Decimal(str(point.height))
    side = 'LONG' if point.cross == 'GOLDEN' else 'SHORT'
    ratio = None
    relation = 'UNKNOWN'
    if o.previous_volume is not None and o.volume is not None:
        if o.previous_volume == 0:
            relation = 'ZERO_BASELINE'
        else:
            ratio = o.volume / o.previous_volume
            relation = 'LOWER' if ratio < 1 else 'HIGHER' if ratio > 1 else 'EQUAL'
    return CrossChartFacts(
        ChartScope(o.product, o.frequency, side), o.contract, o.bar_end, o.confirmed_at,
        o.source_identity, o.previous_source_identity, height, o.close, height / o.close if o.close else None,
        ratio, relation, o.close - o.ema21 if o.close is not None and o.ema21 is not None else None,
    )


def reviewed_label(facts: CrossChartFacts, review: CrossChartReview, *, as_of: datetime) -> NearZeroLabel | None:
    """Return a label only for the reviewed chart and when that review was already known."""
    if (as_of.utcoffset() is None or review.reviewed_at.utcoffset() is None
            or not facts.confirmed_at <= review.reviewed_at <= as_of
            or not _source(review.source_identity) or review.facts != facts or review.label not in ('NEAR', 'FAR')):
        return None
    return review.label


def seen_labels(scope: ChartScope, reviews: tuple[CrossChartReview, ...], *, as_of: datetime) -> frozenset[NearZeroLabel]:
    """List observed case labels within a single product, timeframe and direction."""
    by_anchor: dict[tuple[str, datetime], set[NearZeroLabel]] = {}
    for review in reviews:
        if review.facts.scope == scope:
            label = reviewed_label(review.facts, review, as_of=as_of)
            if label is not None:
                by_anchor.setdefault((review.facts.contract, review.facts.bar_end), set()).add(label)
    return frozenset(label for labels in by_anchor.values() if len(labels) == 1 for label in labels)


def previous_extreme_broken(observation: ExitObservation, side: Side, *, as_of: datetime) -> bool | None:
    """A chart fact for review. The short side compares the close with the previous high."""
    if side not in ('LONG', 'SHORT'):
        raise ValueError('ORIGINAL_CHART_SIDE_INVALID')
    if as_of.utcoffset() is None or observation.confirmed_at > as_of or observation.previous_bar_end is None:
        return None
    if side == 'SHORT':
        return observation.close > observation.previous_high if observation.previous_high is not None else None
    return observation.close < observation.previous_low if observation.previous_low is not None else None
