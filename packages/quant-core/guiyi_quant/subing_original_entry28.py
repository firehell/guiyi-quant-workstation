"""Owner-calibrated Original entry decisions for offline research."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from fractions import Fraction
import re
from typing import Literal

from .subing_original_entry27 import ShortFacts, _aware, _finite, _visible, review_period27
from .subing_original_period_review import PeriodFact, Side


POLICY = 'subing_original_entry28_review12_v1'
_ORDER = ('5m', '15m', '30m', '60m', '1d')
_SCOPES = frozenset({('jm', '15m', 'LONG'), ('jm', '5m', 'SHORT'), ('jm', '30m', 'SHORT'),
                     ('jm', '60m', 'SHORT'), ('sa', '30m', 'SHORT')})
_CONTRACTS = {'jm': re.compile(r'JM\d{2}(?:0[1-9]|1[0-2])(?:\.DCE)?'),
              'sa': re.compile(r'SA\d{1,2}(?:0[1-9]|1[0-2])(?:\.CZCE)?')}


@dataclass(frozen=True, slots=True)
class GeometryAnchor:
    """A human geometry judgment only. The caller supplies the versioned calibration set."""

    identity: str
    market: ShortFacts
    side: Side
    geometry: Literal['NEAR', 'FAR']


@dataclass(frozen=True, slots=True)
class PriorAverage:
    bar: PeriodFact
    slope: Decimal
    close_minus_average: Decimal | None = None


@dataclass(frozen=True, slots=True)
class EntryFacts:
    """Adjacent completed local cross and moving averages from the same physical tape."""

    market: ShortFacts
    side: Side
    basis: Literal['SMA21', 'EMA21']
    prior: tuple[PriorAverage, ...] = ()


@dataclass(frozen=True, slots=True)
class EntryFinding:
    action: str
    reason: str
    geometry: str = 'UNPROVEN'
    near_donors: tuple[str, ...] = ()
    far_donors: tuple[str, ...] = ()
    volume_ratio: str | None = None
    counterfactual: bool = False
    intent: None = None


@dataclass(frozen=True, slots=True)
class PeriodFinding:
    action: str
    recent_frequencies: tuple[str, ...] = ()
    intent: None = None


def _scope(market, side):
    return market.product, market.frequency, side


def _physical(market):
    return market.product, market.contract, market.frequency, market.bar_end


def _completed(market, as_of):
    contract = _CONTRACTS[market.product]
    return (type(market.trading_day) is date and isinstance(market.contract, str)
            and contract.fullmatch(market.contract) is not None and _visible(market, as_of))


def _distance(market):
    points = abs(Fraction(market.height))
    return points, points / Fraction(market.close)


def _bounds(target, anchors, *, before_target_day):
    market = target.market
    points, relative = _distance(market)
    near, far = set(), set()
    for anchor in anchors:
        donor = anchor.market
        if (_scope(market, target.side) != _scope(donor, anchor.side)
                or not _completed(donor, donor.confirmed_at) or market.height * donor.height <= 0
                or market.source == donor.source or _physical(market) == _physical(donor)
                or market.trading_day == donor.trading_day
                or before_target_day and not (donor.trading_day < market.trading_day
                                              and donor.confirmed_at < market.bar_end)):
            continue
        donor_points, donor_relative = _distance(donor)
        if anchor.geometry == 'NEAR' and points <= donor_points and relative <= donor_relative:
            near.add(anchor.identity)
        if anchor.geometry == 'FAR' and points >= donor_points and relative >= donor_relative:
            far.add(anchor.identity)
    return tuple(sorted(near)), tuple(sorted(far))


def _prior_market(facts):
    market = facts.market
    visible = {}
    for point in facts.prior:
        bar = point.bar
        if ((bar.product, bar.contract) != (market.product, market.contract)
                or bar.role != 'EMA_SIDE' or bar.completed is not True or not bar.source_identity
                or not _aware(bar.bar_end) or not _aware(bar.confirmed_at)
                or not bar.bar_end <= bar.confirmed_at < market.bar_end
                or not _finite(point.slope)
                or point.close_minus_average is not None and not _finite(point.close_minus_average)):
            continue
        if bar.frequency in visible and visible[bar.frequency] != point:
            return None
        visible[bar.frequency] = point
    return visible


def evaluate_entry(facts: EntryFacts, anchors: tuple[GeometryAnchor, ...], *, as_of: datetime,
                   hypothetical_volume: Decimal | None = None, before_target_day: bool = True) -> EntryFinding:
    """Apply A23–A25. Use only separately versioned geometry judgments across charts.

    The default accepts only evidence from earlier completed market days. The
    retrospective sensitivity check can opt into donors from other trading days.
    Volume is displayed per scenario. Entry findings carry no executable intent.
    """
    market = facts.market
    scenario = hypothetical_volume is not None
    if scenario and (not _finite(hypothetical_volume) or hypothetical_volume < 0):
        raise ValueError('ENTRY28_INVALID_HYPOTHETICAL_VOLUME')
    if _scope(market, facts.side) not in _SCOPES:
        return EntryFinding('WAIT_EVIDENCE', 'REVIEWED_SCOPE_REQUIRED', counterfactual=scenario)
    expected_basis = 'SMA21' if market.frequency == '5m' else 'EMA21'
    if facts.basis != expected_basis or not _completed(market, as_of):
        return EntryFinding('WAIT_EVIDENCE', 'COMPLETED_PHYSICAL_PREFIX_AND_AVERAGE_REQUIRED', counterfactual=scenario)

    near, far = _bounds(facts, anchors, before_target_day=before_target_day)
    geometry = 'CONFLICT' if near and far else 'NEAR' if near else 'FAR' if far else 'UNPROVEN'
    current_volume = hypothetical_volume if scenario else market.volume
    ratio = None
    if (_finite(current_volume) and current_volume >= 0
            and _finite(market.previous_volume) and market.previous_volume > 0):
        ratio = str(Fraction(current_volume) / Fraction(market.previous_volume))

    def result(action, reason):
        return EntryFinding(action, reason, geometry, near, far, ratio, scenario)

    slope = market.slope
    if slope is None:
        return result('WAIT_EVIDENCE', 'LOCAL_SLOPE_UNPROVEN')
    if facts.side == 'SHORT' and slope == 0:
        return result('OBSERVE', 'A24_FLAT_SHORT_AVERAGE_WAIT')
    if facts.side == 'SHORT' and slope > 0 or facts.side == 'LONG' and slope <= 0:
        return result('DO_NOT_OPEN', 'LOCAL_AVERAGE_NOT_WITH_TRADE')

    prior = _prior_market(facts)
    if prior is None:
        return result('WAIT_EVIDENCE', 'CONFLICTING_PRIOR_COMPLETED_AVERAGES')
    if (market.product, market.frequency, facts.side) == ('jm', '60m', 'SHORT'):
        daily = prior.get('1d')
        if daily is None or daily.close_minus_average is None:
            return result('WAIT_EVIDENCE', 'A25_STRICT_PRIOR_DAILY_PRICE_REQUIRED')
        if daily.close_minus_average > 0:
            return result('DO_NOT_OPEN', 'A25_PRIOR_DAILY_CLOSE_ABOVE_AVERAGE')
        if daily.close_minus_average == 0:
            return result('WAIT_EVIDENCE', 'A25_PRIOR_DAILY_CLOSE_AT_AVERAGE')
    if (market.product, market.frequency, facts.side) == ('jm', '15m', 'LONG'):
        if not {'30m', '60m'} <= prior.keys():
            return result('WAIT_EVIDENCE', 'A16_STRICT_PRIOR_30M_AND_60M_REQUIRED')
        if prior['30m'].slope * prior['60m'].slope < 0:
            return result('DO_NOT_OPEN', 'A16_OPPOSITE_30M_AND_60M_AVERAGES')
        if 0 in (prior['30m'].slope, prior['60m'].slope):
            return result('WAIT_EVIDENCE', 'A16_FLAT_UPPER_AVERAGE_UNPROVEN')
    if geometry == 'NEAR':
        return result('OPEN_LONG' if facts.side == 'LONG' else 'OPEN_SHORT', 'A23_ALIGNED_SLOPE_AND_NEAR_CROSS')
    if geometry == 'FAR':
        return result('DO_NOT_OPEN', 'A23_FAR_CROSS_NO_ENTRY')
    return result('WAIT_EVIDENCE', 'A24_SIGNED_GEOMETRY_CONFLICT' if near and far else 'A24_SIGNED_GEOMETRY_UNPROVEN')


def review_period28(cursor, state, *, incoming, background, verified_pullback_support=None, **clock):
    """Select the recent two qualified periods while retaining the existing management clock."""
    collision, action = review_period27(cursor, state, incoming=tuple(incoming), background=tuple(background),
                                        verified_pullback_support=verified_pullback_support, **clock)
    if action == 'RECHECK_ADD_ONLY_QUANTITY_AND_TRIGGER_UNPROVEN':
        return collision, PeriodFinding('OBSERVE_PULLBACK_NO_AUTOMATIC_ADD')
    periods = tuple(sorted({fact.frequency for fact in collision.independently_qualified}, key=_ORDER.index))
    if action == 'WAIT_RECENT_ONE_OR_TWO_PERIOD_SELECTION':
        if collision.cross_relation == 'OPPOSITE_SIDES':
            return collision, PeriodFinding('WAIT_OPPOSITE_PERIOD_CROSSES')
        if len(periods) == 2:
            return collision, PeriodFinding('REVIEW_TWO_RECENT_QUALIFIED_PERIODS', periods)
        if len(periods) > 2:
            return collision, PeriodFinding('WAIT_SIMULTANEOUS_PERIOD_TIE_BREAK')
    return collision, PeriodFinding(action)
