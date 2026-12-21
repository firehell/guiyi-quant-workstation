"""Price-normalized comparison with a longer, label-free MACD background."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from statistics import median

from . import subing_original_entry31 as original
from .subing_original_entry27 import _aware
from .subing_original_entry28 import EntryFacts, EntryFinding, _completed
from .subing_original_entry29 import AdjacentAverage
from .subing_original_entry32 import CrossPrefix


POLICY = 'jm_15m_same_contract_price_normalized_median_ratio_20_v1'
LOOKBACK_CROSSES = 20


@dataclass(frozen=True, slots=True)
class BackgroundFinding:
    geometry: str
    reason: str
    count: int = 0
    first_reference: datetime | None = None
    last_reference: datetime | None = None
    target_distance: str | None = None
    median_distance: str | None = None
    ratio: str | None = None


def estimate_background_geometry(facts: EntryFacts, prefix: CrossPrefix | None, *, as_of: datetime) -> BackgroundFinding:
    target = facts.market
    if ((target.product, target.frequency) != ('jm', '15m') or facts.side not in ('LONG', 'SHORT')
            or facts.basis != 'EMA21' or not _completed(target, as_of) or target.height == 0):
        return BackgroundFinding('UNPROVEN', 'BACKGROUND_SCOPE_OR_COMPLETION_UNPROVEN')
    if (prefix is None or (prefix.product, prefix.contract, prefix.frequency) != (
            target.product, target.contract, target.frequency) or not _aware(prefix.covered_through)
            or prefix.covered_through != target.previous_end or not prefix.source_sha256.strip()):
        return BackgroundFinding('UNPROVEN', 'BACKGROUND_CONTIGUOUS_PHYSICAL_PREFIX_REQUIRED')

    endpoints, sources = {}, {}
    for point in prefix.crosses:
        prior = point.market
        if not _aware(prior.bar_end):
            return BackgroundFinding('UNPROVEN', 'BACKGROUND_INVALID_CROSS_CLOCK')
        if prior.bar_end > prefix.covered_through:
            continue
        if ((prior.product, prior.contract, prior.frequency) != (prefix.product, prefix.contract, prefix.frequency)
                or point.side not in ('LONG', 'SHORT') or not _completed(prior, prior.confirmed_at)
                or prior.trading_day > target.trading_day or prior.source == target.source):
            return BackgroundFinding('UNPROVEN', 'BACKGROUND_INVALID_CROSS_SOURCE')
        if endpoints.get(prior.bar_end, point) != point or sources.get(prior.source, prior.bar_end) != prior.bar_end:
            return BackgroundFinding('UNPROVEN', 'BACKGROUND_CONFLICTING_CROSS_SOURCE')
        endpoints[prior.bar_end] = point
        sources[prior.source] = prior.bar_end

    selected = tuple(endpoints[at].market for at in sorted(endpoints)[-LOOKBACK_CROSSES:])
    size = len(selected)
    first, last = (selected[0].bar_end, selected[-1].bar_end) if selected else (None, None)
    if any(point.confirmed_at >= target.bar_end for point in selected):
        return BackgroundFinding('UNPROVEN', 'BACKGROUND_PRECEDING_CROSS_NOT_YET_CONFIRMED', size, first, last)
    if size < LOOKBACK_CROSSES:
        return BackgroundFinding('UNPROVEN', 'BACKGROUND_FEWER_THAN_TWENTY_CROSSES', size, first, last)
    typical = median(abs(Fraction(point.height)) / Fraction(point.close) for point in selected)
    distance = abs(Fraction(target.height)) / Fraction(target.close)
    if typical == 0:
        return BackgroundFinding('UNPROVEN', 'BACKGROUND_ZERO_REFERENCE_MEDIAN', size, first, last, str(distance), '0')
    ratio = distance / typical
    if ratio <= Fraction(1, 2):
        geometry, reason = 'NEAR', 'BACKGROUND_AT_MOST_HALF_MEDIAN'
    elif ratio >= 2:
        geometry, reason = 'FAR', 'BACKGROUND_AT_LEAST_TWICE_MEDIAN'
    else:
        geometry, reason = 'UNPROVEN', 'BACKGROUND_INSIDE_MEDIAN_BAND'
    return BackgroundFinding(geometry, reason, size, first, last, str(distance), str(typical), str(ratio))


def evaluate_background_prefix(facts: EntryFacts, prefix: CrossPrefix | None, *, as_of: datetime,
                               adjacent: AdjacentAverage | None = None, hypothetical_volume: Decimal | None = None,
                               ) -> tuple[BackgroundFinding, EntryFinding]:
    evidence = estimate_background_geometry(facts, prefix, as_of=as_of)
    decision = original.evaluate_entry(facts, (), as_of=as_of, adjacent=adjacent, hypothetical_volume=hypothetical_volume)
    decision = replace(decision, geometry=evidence.geometry)
    if decision.reason != 'A24_SIGNED_GEOMETRY_UNPROVEN':
        return evidence, decision
    action = {'NEAR': 'OPEN_LONG' if facts.side == 'LONG' else 'OPEN_SHORT', 'FAR': 'DO_NOT_OPEN'}.get(
        evidence.geometry, 'WAIT_EVIDENCE')
    return evidence, replace(decision, action=action, reason=evidence.reason)
