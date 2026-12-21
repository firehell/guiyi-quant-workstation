"""A label-free comparison with the most recent local MACD swing."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal

from . import subing_original_entry31 as previous
from .subing_original_entry27 import _aware
from .subing_original_entry28 import EntryFacts, EntryFinding, _completed, _distance
from .subing_original_entry29 import AdjacentAverage


POLICY = 'jm_15m_relative_to_two_preceding_opposite_crosses_v1'


@dataclass(frozen=True, slots=True)
class CrossPrefix:
    """Completed physical-contract prefix proved through the target's preceding bar."""

    product: str
    contract: str
    frequency: str
    covered_through: datetime
    source_sha256: str
    crosses: tuple[previous.MarketCross, ...]


@dataclass(frozen=True, slots=True)
class RelativeFinding:
    geometry: str
    reason: str
    references: tuple[previous.MarketCross, ...] = ()


def estimate_relative_geometry(facts: EntryFacts, prefix: CrossPrefix | None, *, as_of: datetime) -> RelativeFinding:
    """Compare both distance measures with the last complete alternating pair."""
    target = facts.market
    if ((target.product, target.frequency) != ('jm', '15m') or facts.side not in ('LONG', 'SHORT')
            or facts.basis != 'EMA21' or not _completed(target, as_of) or target.height == 0):
        return RelativeFinding('UNPROVEN', 'RELATIVE_SCOPE_OR_COMPLETION_UNPROVEN')
    if (prefix is None or (prefix.product, prefix.contract, prefix.frequency) != (
            target.product, target.contract, target.frequency)
            or not _aware(prefix.covered_through) or prefix.covered_through != target.previous_end
            or not prefix.source_sha256.strip()):
        return RelativeFinding('UNPROVEN', 'RELATIVE_ADJACENT_MARKET_PREFIX_UNPROVEN')

    by_endpoint, sources = {}, {}
    for cross in prefix.crosses:
        bar = cross.market
        if not _aware(bar.bar_end) or not _aware(bar.confirmed_at):
            return RelativeFinding('UNPROVEN', 'RELATIVE_INVALID_CROSS_CLOCK')
        if bar.bar_end > prefix.covered_through:
            continue
        if ((bar.product, bar.contract, bar.frequency) != (prefix.product, prefix.contract, prefix.frequency)
                or cross.side not in ('LONG', 'SHORT') or not _completed(bar, bar.confirmed_at)
                or bar.trading_day > target.trading_day or bar.source == target.source):
            return RelativeFinding('UNPROVEN', 'RELATIVE_INVALID_CROSS_SOURCE')
        if bar.confirmed_at >= target.bar_end:
            return RelativeFinding('UNPROVEN', 'RELATIVE_PRIOR_CROSS_NOT_YET_CONFIRMED')
        if by_endpoint.get(bar.bar_end, cross) != cross or sources.get(bar.source, bar.bar_end) != bar.bar_end:
            return RelativeFinding('UNPROVEN', 'RELATIVE_CONFLICTING_CROSS_SOURCE')
        by_endpoint[bar.bar_end] = cross
        sources[bar.source] = bar.bar_end
    references = tuple(by_endpoint[at] for at in sorted(by_endpoint)[-2:])
    if len(references) != 2 or references[0].side == references[1].side:
        return RelativeFinding('UNPROVEN', 'RELATIVE_COMPLETE_PREVIOUS_SWING_REQUIRED', references)
    absolute, relative = _distance(target)
    points, ratios = zip(*(_distance(cross.market) for cross in references), strict=True)
    if absolute < min(points) and relative < min(ratios):
        return RelativeFinding('NEAR', 'RELATIVE_CLOSER_THAN_BOTH_PREVIOUS_CROSSES', references)
    if absolute > max(points) and relative > max(ratios):
        return RelativeFinding('FAR', 'RELATIVE_FARTHER_THAN_BOTH_PREVIOUS_CROSSES', references)
    return RelativeFinding('UNPROVEN', 'RELATIVE_BETWEEN_OR_DISTANCE_DISAGREEMENT', references)


def evaluate_relative_prefix(facts: EntryFacts, prefix: CrossPrefix | None, *, as_of: datetime,
                             adjacent: AdjacentAverage | None = None, hypothetical_volume: Decimal | None = None,
                             ) -> tuple[RelativeFinding, EntryFinding]:
    evidence = estimate_relative_geometry(facts, prefix, as_of=as_of)
    finding = previous.evaluate_entry(facts, (), as_of=as_of, adjacent=adjacent, hypothetical_volume=hypothetical_volume)
    finding = replace(finding, geometry=evidence.geometry)
    if finding.reason != 'A24_SIGNED_GEOMETRY_UNPROVEN':
        return evidence, finding
    if evidence.geometry == 'NEAR':
        return evidence, replace(finding, action='OPEN_LONG' if facts.side == 'LONG' else 'OPEN_SHORT', reason=evidence.reason)
    if evidence.geometry == 'FAR':
        return evidence, replace(finding, action='DO_NOT_OPEN', reason=evidence.reason)
    return evidence, replace(finding, reason=evidence.reason)
