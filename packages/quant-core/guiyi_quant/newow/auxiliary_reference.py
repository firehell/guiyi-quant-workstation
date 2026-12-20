"""Repainting, non-executable chart references for a single futures prefix."""
from decimal import Decimal

from .product_contracts import ProductBar

LEVELS = tuple(map(Decimal, ("0.382", "0.5", "0.618")))
WAVES = "12345ABC"


def _positive(value):
    return value.is_finite() and value > 0


def _fibonacci(bars):
    window = bars[-10:]
    if len(window) < 10:
        return {"reason": "INSUFFICIENT_BARS"}
    current = window[-1].close
    if not _positive(current) or any(
        not _positive(b.low) or not _positive(b.high) or b.low > b.high for b in window
    ):
        return {"reason": "INVALID_PRICE"}
    low, high = min(b.low for b in window), max(b.high for b in window)
    span = high - low
    if not span:
        return {"reason": "FLAT_RANGE"}
    levels = [low + span * ratio for ratio in LEVELS]
    nearest = min(range(3), key=lambda i: abs(current - levels[i]))
    position = max(0, min(100, (current - low) * 100 / span))
    return {
        "reason": None, "low": str(low), "high": str(high), "current": str(current),
        "range_source": "high_low_10", "levels": list(map(str, levels)), "position": str(position),
        "zone": sum(current >= level for level in levels),
        "near": nearest if abs(current - levels[nearest]) <= span * Decimal("0.04") else None,
    }


def _waves(bars):
    if len(bars) < 20:
        return {"reason": "INSUFFICIENT_BARS"}
    if not all(_positive(bar.close) for bar in bars):
        return {"reason": "INVALID_PRICE"}

    def pivot(index, kind, confirmation=None):
        return {
            "index": index, "kind": kind, "price": str(bars[index].close),
            "bar_end": bars[index].bar_end.isoformat(),
            "confirmed_at": bars[confirmation].bar_end.isoformat() if confirmation is not None else None,
        }

    points = []
    extreme = 0
    rising = True
    for i, bar in enumerate(bars[1:], 1):
        price, prior = bar.close, bars[extreme].close
        if (price > prior if rising else price < prior):
            extreme = i
        elif (price <= prior * Decimal(".95") if rising else price >= prior * Decimal("1.05")):
            points.append(pivot(extreme, "high" if rising else "low", i))
            rising, extreme = not rising, i
    points.append(pivot(extreme, "high" if rising else "low"))
    if points[0]["kind"] != "low":
        points.insert(0, pivot(0, "low"))
    legs = []
    for label, start, end in zip(WAVES, points, points[1:]):
        first, last = Decimal(start["price"]), Decimal(end["price"])
        legs.append({
            "label": label, "start": start, "end": end, "change_pct": str((last / first - 1) * 100),
            "direction": "up" if last > first else "down",
        })
    return {"reason": None, "legs": legs, "tentative": points[-1], "leg_count": len(points) - 1}


def auxiliary_reference(rows: tuple[ProductBar, ...], cutoff):
    """Only the contiguous eligible suffix. Never skip a hole or splice a roll."""
    if not rows:
        return None
    tail = rows[-1]
    end = tail.bar
    bars = []
    for item in reversed(rows[-60:]):
        bar = item.bar
        if (not bar.completed or not bar.observation_eligible or bar.bar_end > cutoff
                or (bars and bar.bar_end >= bars[-1].bar_end)
                or bar.product != end.product or item.frequency != tail.frequency
                or not tail.calculation_segment_id or item.calculation_segment_id != tail.calculation_segment_id
                or bar.physical_contract != end.physical_contract or bar.segment_id != end.segment_id):
            break
        bars.append(bar)
    if not bars:
        return None
    bars.reverse()
    return {
        "version": "newow_aux_3544_v1", "page_kernel_parity": True, "page_parity": False,
        "executable": False,
        "frequency": tail.frequency.value, "physical_contract": end.physical_contract,
        "segment_id": end.segment_id, "calculation_segment_id": tail.calculation_segment_id,
        "bar_end": end.bar_end.isoformat(), "count": len(bars), "price_source": "completed_close",
        "fibonacci": _fibonacci(bars), "waves": _waves(bars),
    }
