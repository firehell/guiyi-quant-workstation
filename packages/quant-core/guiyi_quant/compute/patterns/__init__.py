"""Completed-bar price patterns for research and charting."""

from collections import Counter, deque
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
import json

from ..contracts import (
    EMPTY_PREFIX_DIGEST, BarSeries, CompletedBar, FeaturePoint, SeriesIdentity, Status,
    extend_prefix_digest, hash_parameters,
)
from ..price_action import strict_pivot
from ..registry import IndicatorDefinition, Parameter, input_problem
from .geometry import PATTERN_TYPES, Geometry, PatternBoundary, PatternPoint, reversal, structures

FORMULA_VERSION = "guiyi_classic_patterns_v1"
BACKEND_VERSION = "pt-lib:0e6b590240ab1dee2ce8627b27cfaca67942c3ad"
_FIELDS = ("high", "low", "close", "volume")
_MAX_SPAN = 120
_MAX_AGE = 60
_RETEST_BARS = 10
DEFAULT_PIVOT_WINDOW = 6
_ATR_PERIOD = 15
_COUNT_STATES = ("confirmed", "breakout", "retest")


class PatternState(StrEnum):
    FORMING = "FORMING"
    CANDIDATE = "CANDIDATE"
    CONFIRMED = "CONFIRMED"
    BREAKOUT = "BREAKOUT"
    RETEST = "RETEST"
    INVALID = "INVALID"


@dataclass(frozen=True, slots=True)
class PatternEvent:
    pattern_id: str
    source: SeriesIdentity
    formula_version: str
    parameters_hash: str
    geometry: Geometry
    state: PatternState
    reason: str
    bar_end: datetime
    trading_day: str
    bar_index: int
    confirmed_at: datetime
    available_at: datetime
    first_available_at: datetime
    boundary: PatternBoundary | None = None


@dataclass(frozen=True, slots=True)
class PatternFrame:
    point: FeaturePoint
    events: tuple[PatternEvent, ...] = ()


@dataclass(slots=True)
class _Tracked:
    geometry: Geometry
    first_available_at: datetime
    state: PatternState
    expires: int
    breakout: PatternBoundary | None = None
    breakout_index: int = -1
    tolerance: float = 0.0


class PatternEngine:
    """One mutable owner per verified stream. Rebuild from the same prefix on restart."""

    def __init__(self, source: SeriesIdentity, *, left: int = DEFAULT_PIVOT_WINDOW, right: int = DEFAULT_PIVOT_WINDOW) -> None:
        for value in (left, right):
            Parameter(DEFAULT_PIVOT_WINDOW, 1, 30).validate(value)
        self.source = source
        self.left, self.right = left, right
        self.parameters_hash = hash_parameters({"left": left, "right": right})
        self.prefix_digest = EMPTY_PREFIX_DIGEST
        self._bars: deque[tuple[CompletedBar, datetime]] = deque(maxlen=left + right + 1)
        self._pivots: deque[PatternPoint] = deque()
        self._closes: deque[float] = deque(maxlen=_MAX_SPAN + 1)
        self._ranges: deque[tuple[float, float]] = deque(maxlen=_ATR_PERIOD)
        self._active: dict[str, _Tracked] = {}
        self._finished: dict[str, int] = {}
        self._index = -1
        self._last: CompletedBar | None = None
        self._last_digest: str | None = None
        self._frame: PatternFrame | None = None
        self._interrupted = False

    @classmethod
    def replay(
        cls, series: BarSeries, *, as_of: datetime, left: int = DEFAULT_PIVOT_WINDOW,
        right: int = DEFAULT_PIVOT_WINDOW,
    ) -> tuple[PatternFrame, ...]:
        engine = cls(series.identity, left=left, right=right)
        return tuple(engine.advance(bar) for bar in series.bars[:series.available_count(as_of)])

    def advance(self, bar: CompletedBar) -> PatternFrame:
        if (bar.physical_contract, bar.segment_id) != (self.source.physical_contract, self.source.segment_id):
            raise ValueError("STATE_SOURCE_CHANGED")
        digest = extend_prefix_digest(EMPTY_PREFIX_DIGEST, bar)
        previous = self._last
        if previous is not None and bar.bar_end <= previous.bar_end:
            if digest == self._last_digest:
                return PatternFrame(self._frame.point)
            raise ValueError("STATE_INPUT_OUT_OF_ORDER_OR_REVISED")
        at = max(bar.available_at, self._frame.point.available_at) if self._frame else bar.available_at
        self._index += 1
        self._last, self._last_digest = bar, digest
        self.prefix_digest = extend_prefix_digest(self.prefix_digest, bar)
        problem = input_problem(bar, _FIELDS)
        if problem or self._interrupted:
            events = tuple(self._event(key, active, PatternState.INVALID, "INPUT_PREFIX_INTERRUPTED", bar, at)
                           for key, active in self._active.items())
            self._active.clear()
            self._interrupted = True
            status, diagnostic = problem or (Status.UNKNOWN, "INPUT_PREFIX_INTERRUPTED")
            self._frame = PatternFrame(FeaturePoint(bar.bar_end, at, status, diagnostic=diagnostic), events)
            return self._frame

        high, low, close = bar.high, bar.low, bar.close
        prior_close = previous.close if previous else close
        self._ranges.append((high - low, max(high - low, abs(high - prior_close), abs(low - prior_close))))
        self._bars.append((bar, at))
        self._closes.append(close)
        index = self._index
        while self._pivots and self._pivots[0].index < index - _MAX_SPAN:
            self._pivots.popleft()
        if len(self._bars) == self._bars.maxlen:
            pivot = self._pivot(self.left, confirmed=True)
            if pivot:
                self._pivots.append(pivot)
        else:
            pivot = None

        if len(self._ranges) < _ATR_PERIOD or index < self.left + self.right:
            self._frame = PatternFrame(FeaturePoint(bar.bar_end, at, Status.WARMING, diagnostic="LOOKBACK_REQUIRED"))
            return self._frame

        width = sum(item[0] for item in self._ranges) / _ATR_PERIOD
        atr = sum(item[1] for item in self._ranges) / _ATR_PERIOD
        events = []
        for key, active in tuple(self._active.items()):
            changed = self._progress(key, active, bar, at, prior_close, atr)
            if changed:
                events.append(changed)
        self._finished = {key: expiry for key, expiry in self._finished.items() if expiry >= index}

        if width > 0:
            for geometry, state in self._detect(pivot, width, atr):
                key = self._key(geometry)
                active = self._active.get(key)
                if key in self._finished or (active and active.state in (
                    PatternState.CONFIRMED, PatternState.BREAKOUT, PatternState.RETEST,
                )):
                    continue
                if state is not PatternState.FORMING and not self._inside(geometry, close, index):
                    continue
                if active and (active.state, active.geometry) == (state, geometry):
                    continue
                if active and active.state is PatternState.CANDIDATE and state is PatternState.FORMING:
                    continue
                active = _Tracked(geometry, active.first_available_at if active else at, state, index + _MAX_AGE)
                self._active[key] = active
                events.append(self._event(key, active, state, "GEOMETRY", bar, at))
        for key, active in tuple(self._active.items()):
            if active.state is not PatternState.CANDIDATE:
                continue
            provisional = active.geometry.points[-1]
            too_old = index - provisional.index >= self.right
            superseded = (high >= provisional.price if provisional.side == "high" else low <= provisional.price)
            if index > provisional.index and (too_old or superseded):
                fallback = reversal(active.geometry.points[:-1], width, atr, partial=True)
                if fallback is None:
                    active.state = PatternState.INVALID
                    del self._active[key]
                else:
                    active.geometry, active.state = fallback, PatternState.FORMING
                events.append(self._event(key, active, active.state, "PIVOT_NOT_CONFIRMED", bar, at))

        counts = Counter((event.geometry.kind, event.state.value.lower()) for event in events if event.reason != "TOUCH")
        active_counts = Counter(
            item.geometry.kind for item in self._active.values()
            if item.state in (PatternState.CONFIRMED, PatternState.BREAKOUT, PatternState.RETEST)
        )
        values = {f"{kind}_active": active_counts[kind] for kind in PATTERN_TYPES}
        values.update({f"{kind}_{state}": counts[kind, state] for kind in PATTERN_TYPES for state in _COUNT_STATES})
        self._frame = PatternFrame(FeaturePoint(bar.bar_end, at, Status.READY, values), tuple(events))
        return self._frame

    def _pivot(self, position: int, *, confirmed: bool) -> PatternPoint | None:
        rows = tuple(self._bars)
        bar, at = rows[position]
        extremes = [
            (side, getattr(bar, side)) for side in ("high", "low")
            if strict_pivot(getattr(bar, side), [getattr(row, side) for row, _ in rows[position-self.left:position]],
                            [getattr(row, side) for row, _ in rows[position+1:]], high=side == "high")
        ]
        # An outside Bar has unknown high/low ordering.
        if len(extremes) != 1:
            return None
        side, price = extremes[0]
        confirming, available = rows[-1]
        return PatternPoint(
            self._index - (len(rows) - position - 1), bar.bar_end, bar.trading_day.isoformat(), price, side,
            bar.volume, confirming.bar_end if confirmed else None, confirming.confirmed_at if confirmed else None,
            available if confirmed else at,
        )

    def _detect(self, pivot, width, atr):
        alternating = []
        for point in self._pivots:
            if alternating and point.side == alternating[-1].side:
                previous = alternating[-1]
                stronger = point.price > previous.price if point.side == "high" else point.price < previous.price
                if stronger:
                    alternating[-1] = point
            else:
                alternating.append(point)
        if pivot:
            for geometry in structures(tuple(self._pivots), width, self._index):
                if self._respects_boundaries(geometry, width):
                    yield geometry, PatternState.CONFIRMED
            for size in (2, 4):
                if len(alternating) >= size:
                    geometry = reversal(tuple(alternating[-size:]), width, atr, partial=True)
                    if geometry:
                        yield geometry, PatternState.FORMING

        provisional = self._pivot(len(self._bars) - 1, confirmed=False)
        for size in (3, 5):
            if len(alternating) >= size:
                geometry = reversal(tuple(alternating[-size:]), width, atr)
                if geometry:
                    yield geometry, PatternState.CONFIRMED
            if provisional and len(alternating) >= size - 1 and provisional.side != alternating[-1].side:
                points = (*alternating[-(size - 1):], provisional)
                geometry = reversal(points, width, atr)
                if geometry:
                    yield geometry, PatternState.CANDIDATE

    def _respects_boundaries(self, geometry, tolerance):
        start = max(boundary.start.index for boundary in geometry.boundaries)
        first = self._index - len(self._closes) + 1
        for index, close in enumerate(self._closes, first):
            if index < start:
                continue
            for boundary in geometry.boundaries:
                distance = close - boundary.price_at(index)
                if (distance if boundary.side == "up" else -distance) > tolerance:
                    return False
        return True

    def _key(self, geometry):
        points = geometry.points
        if geometry.stop is not None and len(points) in (3, 5):
            points = points[:-1]
        identity = (self.source.product, self.source.physical_contract, self.source.segment_id,
                    self.source.frequency, FORMULA_VERSION, self.parameters_hash, geometry.kind,
                    [(item.bar_end.astimezone(UTC).isoformat(), item.side) for item in points])
        return sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()

    @staticmethod
    def _inside(geometry, close, index):
        return all(close <= boundary.price_at(index) if boundary.side == "up"
                   else close >= boundary.price_at(index) for boundary in geometry.boundaries)

    def _event(self, key, active, state, reason, bar, at, boundary=None):
        return PatternEvent(key, self.source, FORMULA_VERSION, self.parameters_hash, active.geometry,
                            state, reason, bar.bar_end, bar.trading_day.isoformat(), self._index,
                            bar.confirmed_at, at, active.first_available_at, boundary)

    def _progress(self, key, active, bar, at, prior_close, atr):
        index = self._index
        geometry = active.geometry
        stop = geometry.stop
        if active.state is PatternState.FORMING:
            stop = None
        invalid = None
        if index > active.expires:
            invalid = "EXPIRED"
        elif stop is not None and active.state in (PatternState.CONFIRMED, PatternState.CANDIDATE):
            side = geometry.boundaries[0].side
            if (bar.close < stop if side == "up" else bar.close > stop):
                invalid = "STRUCTURE_BREACHED"
        if len(geometry.boundaries) == 2:
            upper, lower = geometry.boundaries
            if upper.price_at(index) <= lower.price_at(index):
                invalid = invalid or "BOUNDARIES_CONVERGED"

        boundary = active.breakout
        if boundary is not None:
            level = boundary.price_at(index)
            up = boundary.side == "up"
            distance = (bar.close - level) * (1 if up else -1)
            if distance < -active.tolerance:
                invalid = invalid or "BREAKOUT_FAILED"
            elif active.state is PatternState.BREAKOUT and index > active.breakout_index + _RETEST_BARS:
                invalid = invalid or "RETEST_EXPIRED"
            if invalid is None and active.state is PatternState.BREAKOUT and distance >= 0:
                touched = bar.low <= level + active.tolerance if up else bar.high >= level - active.tolerance
                if touched:
                    active.state = PatternState.RETEST
                    return self._event(key, active, PatternState.RETEST, "BOUNDARY_RETEST", bar, at, boundary)

        if invalid:
            del self._active[key]
            self._finished[key] = geometry.points[0].index + _MAX_SPAN
            return self._event(key, active, PatternState.INVALID, invalid, bar, at, boundary)
        if active.state is not PatternState.CONFIRMED:
            return None
        for boundary in geometry.boundaries:
            prior, level = boundary.price_at(index-1), boundary.price_at(index)
            crossed = prior_close <= prior and bar.close > level if boundary.side == "up" else (
                prior_close >= prior and bar.close < level
            )
            if crossed:
                active.state = PatternState.BREAKOUT
                active.breakout, active.breakout_index, active.tolerance = boundary, index, atr * 0.5
                active.expires = max(active.expires, index + _RETEST_BARS)
                return self._event(key, active, PatternState.BREAKOUT, "CLOSE_CROSSED", bar, at, boundary)
            if geometry.kind.endswith("trendline") and bar.low <= level <= bar.high:
                return self._event(key, active, PatternState.CONFIRMED, "TOUCH", bar, at, boundary)
        return None


def _calculate(data, parameters):
    engine = PatternEngine(data.source, left=parameters["left"], right=parameters["right"])
    return tuple(engine.advance(bar).point for bar in data.bars), ()


PATTERN_DEFINITION = IndicatorDefinition(
    "classic_patterns", "pattern", FORMULA_VERSION, BACKEND_VERSION, _FIELDS,
    {side: Parameter(DEFAULT_PIVOT_WINDOW, 1, 30) for side in ("left", "right")},
    tuple(f"{kind}_{name}" for kind in PATTERN_TYPES for name in ("active", *_COUNT_STATES)),
    _calculate, lambda params: max(_ATR_PERIOD - 1, int(params["left"]) + int(params["right"])),
    allowed_uses=frozenset(("web", "research", "backtest")), output_schema_version="classic_pattern_counts_v1",
)
