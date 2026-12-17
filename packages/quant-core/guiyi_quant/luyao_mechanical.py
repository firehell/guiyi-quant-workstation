"""Mechanical Luyao research on one rank-one physical 30m segment at a time."""

from bisect import bisect_left, bisect_right
from collections import deque
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from itertools import groupby

from .compute import BarSeries
from .compute.patterns import DEFAULT_PIVOT_WINDOW
from .compute.price_action import strict_pivot
from .luyao_strategy import EntryReview, RiskLevels, Setup, qualify, replay

STRATEGY_ID = "luyao_mechanical"
FORMULA_VERSION = "luyao_confirmed_anchor_fixed_rr_v1"
WARMUP_BARS = 120
PROFILE_ID = "luyao_anchor_pivot_fixed_1r_2r_v1"


@dataclass(frozen=True, slots=True)
class AnchorObservation:
    bar_index: int
    setup: Setup
    obstacle: Decimal | None
    confirmed_prices: tuple[Decimal, ...]


def _nearest(prices, entry, side):
    if side == "LONG":
        i = bisect_right(prices, entry)
        return prices[i] if i < len(prices) else None
    i = bisect_left(prices, entry)
    return prices[i - 1] if i else None


class ConfirmedPivots:
    """Physical prefix only. A pivot is added once the right-hand window is complete."""

    def __init__(self):
        self._bars = deque(maxlen=2 * DEFAULT_PIVOT_WINDOW + 1)
        self.prices = {"high": [], "low": []}

    def advance(self, bar):
        self._bars.append(bar)
        if len(self._bars) < self._bars.maxlen:
            return
        rows, mid = list(self._bars), DEFAULT_PIVOT_WINDOW
        marks = [
            (key, Decimal(str(getattr(rows[mid], key))))
            for key in ("high", "low")
            if strict_pivot(getattr(rows[mid], key), [getattr(b, key) for b in rows[:mid]],
                            [getattr(b, key) for b in rows[mid+1:]], high=key == "high")
        ]
        if len(marks) == 1:
            key, value = marks[0]
            book = self.prices[key]
            i = bisect_left(book, value)
            if i == len(book) or book[i] != value:
                book.insert(i, value)

    def nearest(self, entry, side):
        return _nearest(self.prices["high" if side == "LONG" else "low"], entry, side)


def observations(series: BarSeries, *, as_of: datetime) -> Iterator[AnchorObservation]:
    """Emit existing confirmed setups with the pivot book then available in this segment."""
    signals = replay(series, as_of=as_of)
    if not signals:
        return
    bars = series.bars
    pivots = ConfirmedPivots()
    last = -1
    for bar_end, events in groupby(signals, key=lambda setup: setup.bar_end):
        while last < 0 or bars[last].bar_end < bar_end:
            last += 1
            pivots.advance(bars[last])
        for setup in events:
            known = tuple(pivots.prices["high" if setup.side == "LONG" else "low"])
            yield AnchorObservation(last, setup, _nearest(known, setup.reference_price, setup.side), known)


def fixed_levels(obs: AnchorObservation, *, entry: Decimal, tick_size: Decimal,
                 multiplier: Decimal, margin_per_lot: Decimal, open_interest: int,
                 outside_delivery_and_prior_month: bool, decision_at: datetime) -> RiskLevels:
    """Caller supplies flat, rank-one, single-product context and time-valid contract terms.

    Direction comes from the confirmed event. Its boundary is the structural failure proxy.
    The signal's obstacle remains binding if the next executable price gaps across it.
    """
    setup = obs.setup
    if obs.obstacle is None:
        raise ValueError("CONFIRMED_OPPOSING_PIVOT_MISSING")
    obstacle = _nearest(obs.confirmed_prices, entry, setup.side)
    if obstacle is None:
        obstacle = obs.obstacle
    else:
        obstacle = (min if setup.side == "LONG" else max)(obstacle, obs.obstacle)
    review = EntryReview(
        setup=setup, available_at=setup.available_at,
        evidence_id=f"{PROFILE_ID}/{setup.input_prefix_digest}/{setup.pattern_id}/{setup.trigger}",
        entry=entry, tick_size=tick_size, multiplier=multiplier, margin_per_lot=margin_per_lot,
        open_interest=open_interest, is_rank_one_commodity=True,
        outside_delivery_and_prior_month=outside_delivery_and_prior_month,
        correlated_positions_after_entry=1, product_is_flat=True, direction_allowed=True,
        invalidation=setup.boundary_price, first_obstacle=obstacle,
    )
    return qualify(review, decision_at=decision_at)
