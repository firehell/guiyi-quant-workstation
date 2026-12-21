"""A32 short admission and an independently testable historical geometry hypothesis."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from fractions import Fraction
from statistics import median

from . import subing_original_entry30 as previous
from .subing_original_entry27 import ShortFacts, _aware, _finite
from .subing_original_entry28 import EntryFacts, EntryFinding, _completed, _distance
from .subing_original_entry29 import AdjacentAverage
from .subing_original_period_review import Side


POLICY = 'subing_original_entry31_review15_v1'
PREFIX_POLICY = 'jm_15m_signed_empirical_outer_quartiles_60_v1'
PREFIX_LIMIT = 60
PREFIX_MIN_SAMPLES = 12
PREFIX_MIN_DAYS = 8


@dataclass(frozen=True, slots=True)
class FiveMinuteUpper:
    witness: AdjacentAverage
    basis: str = 'EMA21'


@dataclass(frozen=True, slots=True)
class MarketCross:
    market: ShortFacts
    side: Side


@dataclass(frozen=True, slots=True)
class PrefixFinding:
    geometry: str
    reason: str
    samples: int = 0
    trading_days: int = 0
    through: datetime | None = None
    point_bounds: tuple[str, str] | None = None
    relative_bounds: tuple[str, str] | None = None
    prior_median: str | None = None
    distance_over_median: str | None = None


def review_five_minute_upper(facts: EntryFacts, proof: FiveMinuteUpper | None) -> str:
    """A32 applies the prior 15m EMA21 to JM 5m shorts."""
    local = facts.market
    if (local.product, local.frequency, facts.side) != ('jm', '5m', 'SHORT'):
        return 'A32_OUTSIDE_REVIEWED_SCOPE'
    if proof is None or proof.basis != 'EMA21':
        return 'A32_STRICT_PRIOR_15M_EMA21_REQUIRED'
    witness = proof.witness
    point = witness.average
    upper = point.bar
    if ((upper.product, upper.contract, upper.frequency) != (local.product, local.contract, '15m')
            or upper.role != 'EMA_SIDE' or upper.completed is not True or not upper.source_identity
            or not all(map(_aware, (upper.bar_end, upper.confirmed_at, witness.expected_end, local.bar_end)))
            or not upper.bar_end == witness.expected_end <= upper.confirmed_at < local.bar_end
            or not _finite(point.close_minus_average)):
        return 'A32_STRICT_PRIOR_15M_EMA21_REQUIRED'
    if point.close_minus_average > 0:
        return 'A32_PRIOR_15M_CLOSE_ABOVE_EMA21'
    if point.close_minus_average == 0:
        return 'A32_PRIOR_15M_CLOSE_AT_EMA21'
    return 'A32_PRIOR_15M_CLOSE_BELOW_EMA21'


def evaluate_entry(facts: EntryFacts, reviews: tuple[previous.ReviewedGeometry, ...], *, as_of: datetime,
                   adjacent: AdjacentAverage | None = None, five_minute_upper: FiveMinuteUpper | None = None,
                   hypothetical_volume: Decimal | None = None, mode: previous.Mode = 'POINT_IN_TIME',
                   calibration_as_of: datetime | None = None) -> EntryFinding:
    result = previous.evaluate_entry(facts, reviews, as_of=as_of, adjacent=adjacent, hypothetical_volume=hypothetical_volume,
                                     mode=mode, calibration_as_of=calibration_as_of)
    gate = review_five_minute_upper(facts, five_minute_upper)
    if (gate == 'A32_OUTSIDE_REVIEWED_SCOPE' or facts.basis != 'SMA21' or not _completed(facts.market, as_of)
            or result.reason in ('LOCAL_AVERAGE_NOT_WITH_TRADE', 'LOCAL_SLOPE_UNPROVEN')):
        return result
    if gate == 'A32_PRIOR_15M_CLOSE_ABOVE_EMA21':
        return replace(result, action='DO_NOT_OPEN', reason=gate)
    if gate != 'A32_PRIOR_15M_CLOSE_BELOW_EMA21' and result.action in ('OPEN_SHORT', 'WAIT_EVIDENCE'):
        return replace(result, action='WAIT_EVIDENCE', reason=gate)
    return result


def _identity(market):
    return market.contract, market.frequency, market.bar_end


def _outer_quartiles(values):
    ordered = sorted(values)
    return ordered[(len(ordered) - 1) // 4], ordered[(3 * len(ordered) - 1) // 4]


def estimate_prefix_geometry(facts: EntryFacts, history: tuple[MarketCross, ...], *, as_of: datetime) -> PrefixFinding:
    """Robust empirical reference for each direction and zero-axis side, without answer labels."""
    target = facts.market
    if ((target.product, target.frequency) != ('jm', '15m') or facts.side not in ('LONG', 'SHORT')
            or facts.basis != 'EMA21' or not _completed(target, as_of) or target.height == 0):
        return PrefixFinding('UNPROVEN', 'PREFIX_SCOPE_OR_COMPLETION_UNPROVEN')
    available = {}
    sources = {}
    for point in history:
        prior = point.market
        if ((prior.product, prior.frequency, point.side) != (target.product, target.frequency, facts.side)
                or not _completed(prior, prior.confirmed_at) or prior.height * target.height <= 0
                or prior.trading_day >= target.trading_day or prior.confirmed_at >= target.bar_end
                or prior.source == target.source or _identity(prior) == _identity(target)):
            continue
        key = _identity(prior)
        if available.get(key, prior) != prior or sources.get(prior.source, key) != key:
            return PrefixFinding('UNPROVEN', 'PREFIX_CONFLICTING_BAR_IDENTITIES')
        available[key] = prior
        sources[prior.source] = key
    selected = sorted(available.values(), key=lambda row: (row.bar_end, row.contract))[-PREFIX_LIMIT:]
    count, days = len(selected), len({row.trading_day for row in selected})
    last = selected[-1].confirmed_at if selected else None
    if count < PREFIX_MIN_SAMPLES or days < PREFIX_MIN_DAYS:
        return PrefixFinding('UNPROVEN', 'PREFIX_INSUFFICIENT_DISTINCT_EARLIER_CROSSES', count, days, last)
    points, relative = zip(*map(_distance, selected), strict=True)
    a, b = _outer_quartiles(points)
    c, d = _outer_quartiles(relative)
    point, ratio = _distance(target)
    geometry = 'UNPROVEN'
    if a < b and c < d:
        if point <= a and ratio <= c:
            geometry = 'NEAR'
        elif point >= b and ratio >= d:
            geometry = 'FAR'
    reason = 'HISTORICAL_OUTER_QUARTILES_AGREE' if geometry != 'UNPROVEN' else 'HISTORICAL_MIDDLE_OR_DISTANCE_DISAGREEMENT'
    reference = median(points)
    return PrefixFinding(geometry, reason, count, days, last, (str(a), str(b)), (str(c), str(d)),
                         str(reference), str(point / reference))


def compare_reviewed_context(facts: EntryFacts, references, history: tuple[MarketCross, ...], *, known_at):
    """Research comparison only. No label from the target or a later chart can vote.

    A nearer case must be nearer on all three scales. Overlap and gaps stay unresolved.
    known_at is the review cutoff, independent of each chart's market cutoff.
    """
    market = facts.market
    if not _aware(known_at):
        raise ValueError('ENTRY31_INVALID_REVIEW_CUTOFF')
    profile = estimate_prefix_geometry(facts, history, as_of=market.confirmed_at)
    if (not profile.distance_over_median or profile.through is None or profile.through >= market.bar_end
            or not _completed(market, known_at)):
        return 'UNPROVEN', (), ()
    distances = (*_distance(market), Fraction(profile.distance_over_median))
    near, far = set(), set()
    for review in references:
        anchor = review.anchor
        bar = anchor.market
        if (not _aware(review.known_by) or not review.answer_source
                or not _completed(bar, review.known_by) or review.known_by > known_at
                or (bar.product, bar.frequency, anchor.side) != (market.product, market.frequency, facts.side)
                or bar.height * market.height <= 0 or bar.source == market.source
                or bar.trading_day >= market.trading_day or bar.confirmed_at >= market.bar_end):
            continue
        context = estimate_prefix_geometry(EntryFacts(bar, anchor.side, 'EMA21'), history, as_of=bar.confirmed_at)
        if not context.distance_over_median or context.through is None or context.through >= bar.bar_end:
            continue
        other = (*_distance(bar), Fraction(context.distance_over_median))
        if anchor.geometry == 'NEAR' and all(x <= y for x, y in zip(distances, other, strict=True)):
            near.add(anchor.identity)
        if anchor.geometry == 'FAR' and all(x >= y for x, y in zip(distances, other, strict=True)):
            far.add(anchor.identity)
    classification = 'CONFLICT' if near and far else 'NEAR' if near else 'FAR' if far else 'UNPROVEN'
    return classification, tuple(sorted(near)), tuple(sorted(far))


def evaluate_prefix(facts: EntryFacts, history: tuple[MarketCross, ...], *, as_of: datetime,
                    adjacent: AdjacentAverage | None = None, hypothetical_volume: Decimal | None = None):
    geometry = estimate_prefix_geometry(facts, history, as_of=as_of)
    finding = evaluate_entry(facts, (), as_of=as_of, adjacent=adjacent, hypothetical_volume=hypothetical_volume)
    finding = replace(finding, geometry=geometry.geometry)
    if finding.reason == 'A24_SIGNED_GEOMETRY_UNPROVEN':
        if geometry.geometry == 'NEAR':
            return geometry, replace(finding, action='OPEN_LONG' if facts.side == 'LONG' else 'OPEN_SHORT',
                                     reason='PREFIX_NEAR_AND_ENTRY_CONDITIONS_MET')
        if geometry.geometry == 'FAR':
            return geometry, replace(finding, action='DO_NOT_OPEN', reason='PREFIX_FAR_NO_ENTRY')
    return geometry, finding


review_period31 = previous.review_period30
