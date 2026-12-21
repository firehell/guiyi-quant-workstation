"""Exact two-class natural breaks from strictly preceding physical cross distances."""

from dataclasses import dataclass
from datetime import datetime
from fractions import Fraction

from .subing_original_entry27 import _aware, _finite
from .subing_original_entry28 import _completed, _distance
from .subing_original_entry31 import MarketCross


POLICY = 'same_physical_signed_macd_normalized_natural_break_20_holdout5_v1'
LOOKBACK, HOLDOUT = 20, 5
UNPROVEN = 'UNPROVEN'


@dataclass(frozen=True, slots=True)
class Breaks:
    thresholds: tuple[Fraction, ...]
    error: Fraction | None

    def classify(self, target: Fraction) -> str:
        if not self.thresholds:
            return UNPROVEN
        if target <= self.thresholds[0]:
            return 'NEAR'
        if target > self.thresholds[-1]:
            return 'FAR'
        return UNPROVEN


def natural_breaks(values: tuple[Fraction, ...]) -> Breaks:
    """Minimize pooled within-class SSE over all distinct two-class splits."""
    ordered = sorted(values)
    sums, squares = [Fraction()], [Fraction()]
    for value in ordered:
        sums.append(sums[-1] + value)
        squares.append(squares[-1] + value * value)

    def cost(start, stop):
        total = sums[stop] - sums[start]
        return squares[stop] - squares[start] - total * total / (stop - start)

    candidates = [(cost(0, k) + cost(k, len(ordered)), (ordered[k - 1] + ordered[k]) / 2)
                  for k in range(2, len(ordered) - 1) if ordered[k - 1] < ordered[k]]
    if not candidates:
        return Breaks((), None)
    best = min(error for error, _ in candidates)
    return Breaks(tuple(threshold for error, threshold in candidates if error == best), best)


@dataclass(frozen=True, slots=True)
class Holdout:
    end: datetime
    known: datetime
    fit_through: datetime
    value: str
    frozen: str
    rolling: str
    rolling_thresholds: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Finding:
    geometry: str = UNPROVEN
    full: str = UNPROVEN
    first_fifteen: str = UNPROVEN
    reason: str = 'UNPROVEN'
    distance: str | None = None
    references: tuple[datetime, ...] = ()
    first_fifteen_thresholds: tuple[str, ...] = ()
    full_thresholds: tuple[str, ...] = ()
    full_error: str | None = None
    holdouts: tuple[Holdout, ...] = ()


def evaluate(target: MarketCross, history: tuple[MarketCross, ...], *, as_of: datetime) -> Finding:
    bar = target.market
    group = bar.product, bar.contract, bar.frequency, target.side
    if (bar.product not in ('jm', 'sa') or target.side not in ('LONG', 'SHORT')
            or not _completed(bar, as_of) or bar.height == 0):
        return Finding(reason='COMPLETED_SIGNED_CROSS_REQUIRED')
    available, sources = {}, {}
    for item in history:
        prior = item.market
        if ((prior.product, prior.contract, prior.frequency, item.side) != group
                or not _aware(prior.bar_end) or prior.bar_end >= bar.bar_end
                or not _finite(prior.height) or prior.height * bar.height <= 0):
            continue
        if (not _completed(prior, prior.confirmed_at) or prior.confirmed_at >= bar.bar_end
                or prior.trading_day > bar.trading_day or prior.source == bar.source
                or available.get(prior.bar_end, item) != item or sources.get(prior.source, prior.bar_end) != prior.bar_end):
            return Finding(reason='REFERENCE_TIME_OR_SOURCE_UNPROVEN')
        available[prior.bar_end] = item
        sources[prior.source] = prior.bar_end
    at = tuple(sorted(available)[-LOOKBACK:])
    distance = _distance(bar)[1]
    if len(at) != LOOKBACK:
        return Finding(reason='FEWER_THAN_TWENTY_SIGNED_DIRECTION_CROSSES', distance=str(distance), references=at)
    rows = tuple(available[end].market for end in at)
    values = tuple(_distance(prior)[1] for prior in rows)
    split = LOOKBACK - HOLDOUT
    frozen, full = natural_breaks(values[:split]), natural_breaks(values)
    checks = []
    for index in range(split, LOOKBACK):
        point = rows[index]
        known = tuple(prior.confirmed_at for prior in rows[:index])
        if max(known) >= point.bar_end:
            return Finding(reason='HOLDOUT_STRICT_PREFIX_UNPROVEN', distance=str(distance), references=at)
        rolling = natural_breaks(values[:index])
        value = values[index]
        checks.append(Holdout(point.bar_end, point.confirmed_at, max(known), str(value), frozen.classify(value),
                              rolling.classify(value), tuple(map(str, rolling.thresholds))))
    f20, f15 = full.classify(distance), frozen.classify(distance)
    if f20 == UNPROVEN:
        geometry, reason = UNPROVEN, 'FULL_BREAK_ABSENT_OR_TIED_TARGET_DISAGREEMENT'
    elif f20 != f15 or any(check.frozen == UNPROVEN or check.frozen != check.rolling for check in checks):
        geometry, reason = UNPROVEN, 'HOLDOUT_OR_TARGET_CLASS_UNSTABLE'
    else:
        geometry, reason = f20, 'FULL_AND_STRICT_HOLDOUT_AGREE'
    return Finding(geometry, f20, f15, reason, str(distance), at, tuple(map(str, frozen.thresholds)),
                   tuple(map(str, full.thresholds)), str(full.error) if full.error is not None else None, tuple(checks))
