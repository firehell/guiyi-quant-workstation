"""Review 13 entry and management rules for offline Original research."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from fractions import Fraction

from . import subing_original_entry28 as previous
from .subing_original_entry27 import _aware, _finite


POLICY = 'subing_original_entry29_review13_v1'
ADJACENT_SHORT = {'15m': '30m', '30m': '60m', '60m': '1d'}
MANAGEMENT_PERIODS = ('5m', '15m', '30m', '60m', '1d')


@dataclass(frozen=True, slots=True)
class AdjacentAverage:
    """Same-contract EMA21 fact and the latest prior endpoint proved by the source."""

    expected_end: datetime
    average: previous.PriorAverage


@dataclass(frozen=True, slots=True)
class AdjacentFinding:
    status: str
    frequency: str | None = None
    close_minus_average: Decimal | None = None


@dataclass(frozen=True, slots=True)
class PeriodFinding:
    action: str
    managing_frequency: str | None = None
    qualified_frequencies: tuple[str, ...] = ()
    handover_candidate: str | None = None
    openings: int = 0
    requested_quantity: int | None = None
    intent: None = None


def review_adjacent_short(facts: previous.EntryFacts, adjacent: AdjacentAverage | None) -> AdjacentFinding:
    """Check A27's price side using exactly the preceding eligible completion."""
    market = facts.market
    frequency = ADJACENT_SHORT.get(market.frequency)
    if facts.side != 'SHORT':
        return AdjacentFinding('OUTSIDE_SHORT_RULE')
    if frequency is None:
        return AdjacentFinding('A27_ADJACENT_PERIOD_UNCONFIRMED')
    if adjacent is None:
        return AdjacentFinding('A27_STRICT_PRIOR_ADJACENT_PRICE_REQUIRED', frequency)
    point = adjacent.average
    bar = point.bar
    if ((bar.product, bar.contract, bar.frequency) != (market.product, market.contract, frequency)
            or bar.role != 'EMA_SIDE' or bar.completed is not True or not bar.source_identity
            or not all(map(_aware, (bar.bar_end, bar.confirmed_at, adjacent.expected_end, market.bar_end)))
            or not bar.bar_end == adjacent.expected_end <= bar.confirmed_at < market.bar_end
            or not _finite(point.close_minus_average)):
        return AdjacentFinding('A27_STRICT_PRIOR_ADJACENT_PRICE_REQUIRED', frequency)
    delta = point.close_minus_average
    if delta > 0:
        return AdjacentFinding('A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE', frequency, delta)
    if delta == 0:
        return AdjacentFinding('A27_ADJACENT_UPPER_CLOSE_AT_AVERAGE', frequency, delta)
    return AdjacentFinding('A27_ADJACENT_UPPER_CLOSE_BELOW_AVERAGE', frequency, delta)


def _entry_jm15_short(facts, anchors, *, as_of, hypothetical_volume, before_target_day):
    market = facts.market
    counterfactual = hypothetical_volume is not None
    if counterfactual and (not _finite(hypothetical_volume) or hypothetical_volume < 0):
        raise ValueError('ENTRY29_INVALID_HYPOTHETICAL_VOLUME')
    if facts.basis != 'EMA21' or not previous._completed(market, as_of):
        return previous.EntryFinding('WAIT_EVIDENCE', 'COMPLETED_PHYSICAL_PREFIX_AND_AVERAGE_REQUIRED',
                                     counterfactual=counterfactual)
    near, far = previous._bounds(facts, anchors, before_target_day=before_target_day)
    geometry = 'CONFLICT' if near and far else 'NEAR' if near else 'FAR' if far else 'UNPROVEN'
    volume = hypothetical_volume if counterfactual else market.volume
    ratio = None
    if _finite(volume) and volume >= 0 and _finite(market.previous_volume) and market.previous_volume > 0:
        ratio = str(Fraction(volume) / Fraction(market.previous_volume))

    def result(action, reason):
        return previous.EntryFinding(action, reason, geometry, near, far, ratio, counterfactual)

    slope = market.slope
    if slope is None:
        return result('WAIT_EVIDENCE', 'LOCAL_SLOPE_UNPROVEN')
    if slope == 0:
        return result('OBSERVE', 'A24_FLAT_SHORT_AVERAGE_WAIT')
    if slope > 0:
        return result('DO_NOT_OPEN', 'LOCAL_AVERAGE_NOT_WITH_TRADE')
    if geometry == 'NEAR':
        return result('OPEN_SHORT', 'A23_ALIGNED_SLOPE_AND_NEAR_CROSS')
    if geometry == 'FAR':
        return result('DO_NOT_OPEN', 'A23_FAR_CROSS_NO_ENTRY')
    return result('WAIT_EVIDENCE', 'A24_SIGNED_GEOMETRY_CONFLICT' if near and far else 'A24_SIGNED_GEOMETRY_UNPROVEN')


def evaluate_entry(facts: previous.EntryFacts, anchors: tuple[previous.GeometryAnchor, ...], *, as_of: datetime,
                   adjacent: AdjacentAverage | None = None, hypothetical_volume: Decimal | None = None,
                   before_target_day: bool = True) -> previous.EntryFinding:
    """Apply the adjacent price veto, preserving the earlier rule and geometry columns."""
    gate = review_adjacent_short(facts, adjacent)
    if gate.frequency is None:
        return previous.evaluate_entry(facts, anchors, as_of=as_of, hypothetical_volume=hypothetical_volume,
                                       before_target_day=before_target_day)

    # A27 supplies the relevant prior for the previously scoped A25 daily check.
    prior = tuple(item for item in facts.prior if item.bar.frequency != gate.frequency)
    if gate.close_minus_average is not None:
        prior = (*prior, adjacent.average)
    market = facts.market
    screen = _entry_jm15_short if (market.product, market.frequency) == ('jm', '15m') else previous.evaluate_entry
    result = screen(replace(facts, prior=prior), anchors, as_of=as_of, hypothetical_volume=hypothetical_volume,
                    before_target_day=before_target_day)
    if (market.product not in previous._CONTRACTS or facts.basis != 'EMA21' or not previous._completed(market, as_of)
            or result.reason in ('LOCAL_AVERAGE_NOT_WITH_TRADE', 'LOCAL_SLOPE_UNPROVEN', 'A24_FLAT_SHORT_AVERAGE_WAIT',
                                 'CONFLICTING_PRIOR_COMPLETED_AVERAGES')):
        return result
    if gate.status == 'A27_ADJACENT_UPPER_CLOSE_ABOVE_AVERAGE':
        return replace(result, action='DO_NOT_OPEN', reason=gate.status)
    if gate.status != 'A27_ADJACENT_UPPER_CLOSE_BELOW_AVERAGE' and result.action != 'DO_NOT_OPEN':
        return replace(result, action='WAIT_EVIDENCE', reason=gate.status)
    return result


def _periods(frequencies):
    return tuple(sorted(set(frequencies), key=MANAGEMENT_PERIODS.index))


def review_period29(cursor, state, *, incoming, background, verified_pullback_support=None, **clock):
    """Select one initial manager. Once held, retain the position's existing handover clock."""
    collision, previous_action = previous.review_period28(cursor, state, incoming=incoming, background=background,
                                                          verified_pullback_support=verified_pullback_support, **clock)
    action = previous_action.action
    if collision.finalized.status != 'REVIEWED' or action == 'KEEP_EXISTING_OBLIGATION':
        return collision, PeriodFinding(action)
    qualified = collision.independently_qualified
    frequencies = _periods(fact.frequency for fact in qualified)
    directions = {fact.side for fact in qualified}
    raw_sides = {fact.side for fact in collision.finalized.sequence.crosses}
    if not state.quantity and len(frequencies) >= 2:
        if len(directions) != 1 or raw_sides - directions:
            return collision, PeriodFinding('WAIT_OPPOSITE_PERIOD_CROSSES', qualified_frequencies=frequencies)
        quantity = 4 if action == 'A17_EXISTING_FOUR_PERIOD_ONE_OPEN_DAILY_RULE' else None
        return collision, PeriodFinding('A26_OPEN_ONCE_MANAGED_BY_LARGEST', frequencies[-1], frequencies,
                                       openings=1, requested_quantity=quantity)
    if state.quantity:
        manager = state.period.active_frequency
        if (action == 'KEEP_POSITION_NO_CONFIRMED_PULLBACK_SUPPORT' or action == 'OBSERVE_PULLBACK_NO_AUTOMATIC_ADD'):
            higher = _periods(fact.frequency for fact in qualified if fact.side == state.exit_state.side
                              and MANAGEMENT_PERIODS.index(fact.frequency) > MANAGEMENT_PERIODS.index(manager))
            if higher:
                return collision, PeriodFinding('KEEP_ACTIVE_MANAGER_USE_EXISTING_HANDOVER_RULE', manager,
                                               frequencies, handover_candidate=higher[-1])
        return collision, PeriodFinding(action, manager, frequencies)
    return collision, PeriodFinding(action, qualified_frequencies=frequencies)
