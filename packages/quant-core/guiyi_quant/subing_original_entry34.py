"""Compare the absolute and price-scaled MACD distances over two completed swings."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from fractions import Fraction

from . import subing_original_entry31 as original
from .subing_original_entry27 import _finite
from .subing_original_entry28 import EntryFacts, _completed, _distance
from .subing_original_entry29 import AdjacentAverage
from .subing_original_entry32 import CrossPrefix, estimate_relative_geometry


POLICY = 'jm_15m_dual_distance_two_swing_peaks_v1'
CROSSES = 4


@dataclass(frozen=True, slots=True)
class SwingFinding:
    geometry: str
    reason: str
    target: tuple[str, str] | None = None
    references: tuple[datetime, ...] = ()
    peaks: tuple[tuple[str, str], ...] = ()
    near_boundary: tuple[str, str] | None = None
    far_boundary: tuple[str, str] | None = None


@dataclass(frozen=True, slots=True)
class VolumeFinding:
    relation: str
    raw_ratio: str | None = None
    per_minute_ratio: str | None = None
    bucket_minutes: tuple[int, int] | None = None


def estimate_swing_geometry(facts: EntryFacts, prefix: CrossPrefix | None, *, as_of: datetime) -> SwingFinding:
    recent = estimate_relative_geometry(facts, prefix, as_of=as_of)
    if prefix is None or len(recent.references) != 2:
        return SwingFinding('UNPROVEN', recent.reason)
    # The previous estimator has validated the clocks, physical identity and
    # uniqueness of the full prefix, including entries older than its pair.
    known = {point.market.bar_end: point for point in prefix.crosses if point.market.bar_end <= prefix.covered_through}
    ends = tuple(sorted(known)[-CROSSES:])
    points = tuple(known[end] for end in ends)
    target = _distance(facts.market)
    visible_target = tuple(map(str, target))
    if len(ends) != CROSSES:
        return SwingFinding('UNPROVEN', 'TWO_COMPLETE_SWINGS_REQUIRED', visible_target, ends)
    sides = tuple(point.side for point in points)
    if any(a == b for a, b in zip(sides, sides[1:])) or sides[-1] == facts.side:
        return SwingFinding('UNPROVEN', 'NON_ALTERNATING_SWING_SEQUENCE', visible_target, ends)
    distances = tuple(_distance(point.market) for point in points)
    peaks = tuple(tuple(map(max, zip(*distances[i:i + 2], strict=True))) for i in (0, 2))
    scales = tuple(zip(*peaks, strict=True))
    near_limit = tuple(min(past) / 2 for past in scales)
    far_limit = tuple(max(past) for past in scales)
    geometry, reason = 'UNPROVEN', 'SWING_DISTANCE_IN_BAND_OR_SCALE_DISAGREEMENT'
    if all(distance <= limit for distance, limit in zip(target, near_limit, strict=True)):
        geometry, reason = 'NEAR', 'WITHIN_HALF_OF_BOTH_PAST_SWING_PEAKS'
    elif all(distance > limit for distance, limit in zip(target, far_limit, strict=True)):
        geometry, reason = 'FAR', 'BEYOND_BOTH_PAST_SWING_PEAKS'
    return SwingFinding(geometry, reason, visible_target, ends, tuple(tuple(map(str, peak)) for peak in peaks),
                        tuple(map(str, near_limit)), tuple(map(str, far_limit)))


def compare_volume(facts: EntryFacts, *, as_of: datetime, hypothetical_volume: Decimal | None = None) -> VolumeFinding:
    market = facts.market
    if (market.product, market.frequency) != ('jm', '15m') or not _completed(market, as_of):
        return VolumeFinding('COMPLETED_JM_15M_VOLUME_REQUIRED')
    current = market.volume if hypothetical_volume is None else hypothetical_volume
    previous = market.previous_volume
    if not _finite(current) or current < 0 or not _finite(previous) or previous <= 0:
        return VolumeFinding('VOLUME_UNPROVEN')
    ratio = Fraction(current) / Fraction(previous)
    if market.duration_pair is None:
        return VolumeFinding('BUCKET_DURATION_UNPROVEN', str(ratio))
    previous_minutes, current_minutes, _ = market.duration_pair
    if any(type(minutes) is not int or not 0 < minutes <= 15 for minutes in (previous_minutes, current_minutes)):
        return VolumeFinding('BUCKET_DURATION_UNPROVEN', str(ratio))
    per_minute = ratio * previous_minutes / current_minutes
    minutes = previous_minutes, current_minutes
    if previous_minutes != current_minutes:
        return VolumeFinding('UNEQUAL_BUCKET_DURATION', str(ratio), str(per_minute), minutes)
    relation = 'SHRINKING' if ratio < 1 else 'EQUAL' if ratio == 1 else 'EXPANDING'
    return VolumeFinding(relation, str(ratio), str(per_minute), minutes)


def evaluate_entry(facts: EntryFacts, prefix: CrossPrefix | None, *, as_of: datetime,
                   adjacent: AdjacentAverage | None = None, hypothetical_volume: Decimal | None = None):
    geometry = estimate_swing_geometry(facts, prefix, as_of=as_of)
    volume = compare_volume(facts, as_of=as_of, hypothetical_volume=hypothetical_volume)
    finding = original.evaluate_entry(facts, (), as_of=as_of, adjacent=adjacent, hypothetical_volume=hypothetical_volume)
    finding = replace(finding, geometry=geometry.geometry)
    if finding.reason == 'A24_SIGNED_GEOMETRY_UNPROVEN':
        action = {'NEAR': f'OPEN_{facts.side}', 'FAR': 'DO_NOT_OPEN'}.get(geometry.geometry, 'WAIT_EVIDENCE')
        finding = replace(finding, action=action, reason=geometry.reason)
    return geometry, volume, finding
