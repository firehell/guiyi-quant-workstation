"""Three-scale, market-only geometry for Original JM 15-minute research."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from fractions import Fraction

from . import subing_original_entry31 as original
from .subing_original_entry27 import _aware, _finite
from .subing_original_entry28 import EntryFacts, _completed, _distance
from .subing_original_entry29 import AdjacentAverage


POLICY = 'jm_15m_same_signed_direction_points_price_prior_mean_tr20_v1'
SCALES = ('points', 'points_over_close', 'points_over_mean_tr20')
ATR_LENGTH = 20
REFERENCE_MIN, REFERENCE_MAX = 8, 20


@dataclass(frozen=True, slots=True)
class VolatilityBar:
    contract: str
    end: datetime
    known: datetime
    previous_end: datetime | None
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True, slots=True)
class Distance:
    cross: original.MarketCross
    values: tuple[Fraction, Fraction, Fraction | None]
    mean_tr: Fraction | None
    volatility_at: datetime | None
    volatility_known_at: datetime | None


@dataclass(frozen=True, slots=True)
class Geometry:
    status: str
    reason: str
    scales: tuple[str, ...] = ()
    references: tuple[datetime, ...] = ()
    bounds: tuple[tuple[str, str], ...] = ()


def _volatility_visible(row: Distance) -> bool:
    market = row.cross.market
    return (_aware(row.volatility_at) and _aware(row.volatility_known_at)
            and row.volatility_at == market.previous_end <= row.volatility_known_at < market.bar_end
            and row.mean_tr is not None and row.mean_tr > 0 and row.values[-1] is not None)


def measured_distance(cross: original.MarketCross, bars: tuple[VolatilityBar, ...]) -> Distance:
    """Use the preceding 21 consecutively sourced bars, never the signal bar."""
    market = cross.market
    points, price_ratio = _distance(market)
    raw = Distance(cross, (points, price_ratio, None), None, None, None)
    prior = tuple(bar for bar in bars if _aware(bar.end) and bar.end < market.bar_end)[-(ATR_LENGTH + 1):]
    if (len(prior) != ATR_LENGTH + 1 or prior[-1].end != market.previous_end or any(
            bar.contract != market.contract or not _aware(bar.known) or not bar.end <= bar.known < market.bar_end
            or not all(map(_finite, (bar.high, bar.low, bar.close))) or not 0 < bar.low <= bar.close <= bar.high
            for bar in prior) or any(a.end >= b.end or a.known >= b.known or b.previous_end != a.end
                                     for a, b in zip(prior, prior[1:]))):
        return raw
    ranges = [max(Fraction(b.high) - Fraction(b.low), abs(Fraction(b.high) - Fraction(a.close)),
                  abs(Fraction(b.low) - Fraction(a.close))) for a, b in zip(prior, prior[1:])]
    scale = sum(ranges) / ATR_LENGTH
    return (Distance(cross, (points, price_ratio, points / scale), scale, prior[-1].end, prior[-1].known)
            if scale > 0 else raw)


def estimate(target: Distance, history: tuple[Distance, ...], *, as_of: datetime) -> Geometry:
    cross = target.cross
    bar = cross.market
    if ((bar.product, bar.frequency) != ('jm', '15m') or cross.side not in ('LONG', 'SHORT')
            or not _completed(bar, as_of) or bar.height == 0):
        return Geometry('UNPROVEN', 'JM15_COMPLETED_SIGNED_CROSS_REQUIRED')
    by_end, by_source = {}, {}
    for row in history:
        before = row.cross.market
        if ((before.product, before.contract, before.frequency, row.cross.side)
                != (bar.product, bar.contract, bar.frequency, cross.side)
                or not _aware(before.bar_end) or before.bar_end >= bar.bar_end
                or not _finite(before.height) or before.height * bar.height <= 0):
            continue
        if (not _completed(before, before.confirmed_at) or before.confirmed_at >= bar.bar_end
                or before.trading_day > bar.trading_day or before.source == bar.source
                or by_end.get(before.bar_end, row) != row
                or by_source.get(before.source, before.bar_end) != before.bar_end):
            return Geometry('UNPROVEN', 'REFERENCE_CLOCK_OR_IDENTITY_UNPROVEN')
        by_end[before.bar_end] = row
        by_source[before.source] = before.bar_end
    ends = tuple(sorted(by_end)[-REFERENCE_MAX:])
    if not _volatility_visible(target):
        return Geometry('UNPROVEN', 'TARGET_PRIOR_VOLATILITY_UNPROVEN', references=ends)
    if len(ends) < REFERENCE_MIN:
        return Geometry('UNPROVEN', 'FEWER_THAN_EIGHT_SAME_SIGN_DIRECTION_CROSSES', references=ends)
    rows = tuple(by_end[end] for end in ends)
    if not all(map(_volatility_visible, rows)):
        return Geometry('UNPROVEN', 'REFERENCE_PRIOR_VOLATILITY_UNPROVEN', references=ends)
    verdicts, bounds = [], []
    for current, values in zip(target.values, zip(*(row.values for row in rows), strict=True), strict=True):
        lo, hi = original._outer_quartiles(values)
        bounds.append((str(lo), str(hi)))
        verdicts.append('UNPROVEN' if lo == hi else 'NEAR' if current <= lo else 'FAR' if current >= hi else 'UNPROVEN')
    agree = len(set(verdicts)) == 1 and verdicts[0] != 'UNPROVEN'
    return Geometry(verdicts[0] if agree else 'UNPROVEN', 'THREE_SCALES_AGREE' if agree else 'SCALE_BAND_OR_DISAGREEMENT',
                    tuple(verdicts), ends, tuple(bounds))


def finding(facts: EntryFacts, geometry: Geometry, *, as_of: datetime, adjacent: AdjacentAverage | None = None,
            hypothetical_volume: Decimal | None = None):
    result = original.evaluate_entry(facts, (), as_of=as_of, adjacent=adjacent, hypothetical_volume=hypothetical_volume)
    result = replace(result, geometry=geometry.status)
    if result.reason != 'A24_SIGNED_GEOMETRY_UNPROVEN':
        return result
    action = {'NEAR': f'OPEN_{facts.side}', 'FAR': 'DO_NOT_OPEN'}.get(geometry.status, 'WAIT_EVIDENCE')
    return replace(result, action=action, reason=geometry.reason)
