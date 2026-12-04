"""Price geometry over an already-available prefix of confirmed and provisional pivots."""

from dataclasses import dataclass
from datetime import datetime

from . import _pt_lib

PATTERN_TYPES = (
    "double_bottom", "double_top", "inverse_head_shoulders", "head_shoulders",
    "ascending_triangle", "descending_triangle", "symmetric_triangle", "rectangle",
    "rising_trendline", "falling_trendline", "rising_channel", "falling_channel",
)


@dataclass(frozen=True, slots=True)
class PatternPoint:
    index: int
    bar_end: datetime
    trading_day: str
    price: float
    side: str
    volume: float
    confirmation_bar_end: datetime | None
    confirmed_at: datetime | None
    available_at: datetime


@dataclass(frozen=True, slots=True)
class PatternBoundary:
    role: str
    side: str
    start: PatternPoint
    slope: float = 0.0

    def price_at(self, index: int) -> float:
        return self.start.price + self.slope * (index - self.start.index)


@dataclass(frozen=True, slots=True)
class Geometry:
    kind: str
    points: tuple[PatternPoint, ...]
    boundaries: tuple[PatternBoundary, ...]
    stop: float | None = None


def line(role: str, side: str, first: PatternPoint, last: PatternPoint) -> PatternBoundary:
    return PatternBoundary(role, side, first, (last.price - first.price) / (last.index - first.index))


def reversal(points: tuple[PatternPoint, ...], width: float, atr: float, *, partial: bool = False) -> Geometry | None:
    count = len(points)
    if count not in (2, 3, 4, 5):
        return None
    bottom = points[0].side == "low"
    direction = 1 if bottom else -1
    kind = {
        (True, True): "double_bottom", (False, True): "double_top",
        (True, False): "inverse_head_shoulders", (False, False): "head_shoulders",
    }[bottom, count <= 3]
    a, b, *rest = (point.price * direction for point in points)
    if b <= a:
        return None
    side = "up" if bottom else "down"
    neck = PatternBoundary("neckline", side, points[1])
    if count == 2:
        return Geometry(kind, points, (neck,), points[0].price) if partial else None

    c = rest[0]
    if count == 3:
        # The upstream's final close filter is handled by the lifecycle. Its
        # structural and volume tests use only the three pivot observations.
        predicate = _pt_lib.is_double_bottom if bottom else _pt_lib.is_double_top
        if not predicate(points[0].price, points[1].price, points[2].price,
                         direction * ((b + c) / 2), points[0].volume, points[2].volume, width, atr):
            return None
        return Geometry(kind, points, (neck,), direction * min(a, c))

    d = rest[1]
    if c >= a or d <= a:
        return None
    neck = line("neckline", side, points[1], points[3])
    if count == 4:
        return Geometry(kind, points, (neck,), points[2].price) if partial else None
    e = rest[2]
    predicate = _pt_lib.is_reverse_hns if bottom else _pt_lib.is_hns
    if not predicate(*(point.price for point in points), direction * ((min(b, d) + e) / 2), width):
        return None
    return Geometry(kind, points, (neck,), points[2].price)


def structures(points: tuple[PatternPoint, ...], width: float, index: int) -> tuple[Geometry, ...]:
    results = []
    highs = tuple(point for point in points if point.side == "high")
    lows = tuple(point for point in points if point.side == "low")
    for pool, side, kind in ((highs, "up", "falling_trendline"), (lows, "down", "rising_trendline")):
        if len(pool) < 3 or pool[-1].index != points[-1].index:
            continue
        first, touch, last = pool[-3:]
        boundary = line("resistance" if side == "up" else "support", side, first, last)
        # Inherited three-touch and 0.1% residual rules, using only pivots of
        # the relevant side.
        if ((boundary.slope < 0 if side == "up" else boundary.slope > 0)
                and abs(boundary.price_at(touch.index) - touch.price) <= abs(first.price) * 0.001):
            results.append(Geometry(kind, (first, touch, last), (boundary,)))

    if len(highs) < 2 or len(lows) < 2:
        return tuple(results)
    # Triangles use three touches per side. Other two-boundary structures
    # require two touches per side.
    upper = line("upper", "up", *highs[-2:])
    lower = line("lower", "down", *lows[-2:])
    anchors = tuple(sorted((*highs[-2:], *lows[-2:]), key=lambda point: point.index))
    if upper.price_at(index) > lower.price_at(index):
        if (abs(highs[-1].price - highs[-2].price) <= width
                and abs(lows[-1].price - lows[-2].price) <= width):
            upper_flat = PatternBoundary("upper", "up", highs[-2])
            lower_flat = PatternBoundary("lower", "down", lows[-2])
            if upper_flat.start.price - lower_flat.start.price > 2 * width:
                results.append(Geometry("rectangle", anchors, (upper_flat, lower_flat)))
        elif _pt_lib.channel_slopes_match(upper.slope, lower.slope):
            kind = "rising_channel" if upper.slope > 0 else "falling_channel"
            results.append(Geometry(kind, anchors, (upper, lower)))

    if len(highs) >= 3 and len(lows) >= 3:
        a, c, e = highs[-3:]
        b, d, f = lows[-3:]
        variant = _pt_lib.is_triangle(a.price, b.price, c.price, d.price, e.price, f.price, width)
        if variant:
            upper = PatternBoundary("upper", "up", a) if variant == "Ascending" else line("upper", "up", a, e)
            lower = PatternBoundary("lower", "down", b) if variant == "Descending" else line("lower", "down", b, f)
            if upper.price_at(index) > lower.price_at(index) and upper.slope < lower.slope:
                kind = variant.lower() + "_triangle"
                anchors = tuple(sorted((a, b, c, d, e, f), key=lambda point: point.index))
                results.append(Geometry(kind, anchors, (upper, lower)))
    return tuple(results)
