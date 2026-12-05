"""Prespecified short-lookback obstacle for comparison against blind drawings."""

from decimal import Decimal


def local_obstacle(packet, side):
    """Nearest unbroken two-sided extremum entirely inside the last twenty bars."""
    bars = packet["bars"][-20:]
    long = side == "LONG"
    sign = 1 if long else -1
    extremes = [sign * Decimal(bar["h" if long else "l"]) for bar in bars]
    closes = [sign * Decimal(bar["c"]) for bar in bars]
    here = sign * Decimal(packet["current"])
    eligible = []
    for i in range(2, len(bars) - 2):
        level = extremes[i]
        neighbors = extremes[i - 2:i] + extremes[i + 1:i + 3]
        if level > here and level > max(neighbors) and max(closes[i + 1:]) <= level:
            eligible.append(level)
    return sign * min(eligible) if eligible else None
