"""Physical HTDY execution contract. No account or market-data I/O."""
from datetime import datetime
from decimal import Decimal

LEGACY = "htdy_range_v1"
INDEPENDENT = "htdy_independent_cost_v2"


def slippage_cost(ticks: int, tick: Decimal, multiplier: int | Decimal, quantity: int) -> Decimal:
    """One side, in account currency. Never add this to an already shifted price."""
    if not (type(ticks) is int and ticks >= 0 and type(quantity) is int and quantity > 0
            and type(tick) is Decimal and tick.is_finite() and tick > 0
            and type(multiplier) in (int, Decimal) and Decimal(multiplier).is_finite() and multiplier > 0):
        raise ValueError("HTDY_SLIPPAGE_TERMS_INVALID")
    return tick * multiplier * quantity * ticks


def can_submit(open_at: datetime, received_at: datetime) -> bool:
    """The candidate open must still be in the future when the previous result is known."""
    if open_at.utcoffset() is None or received_at.utcoffset() is None:
        raise ValueError("HTDY_EXECUTION_CLOCK_INVALID")
    return open_at > received_at
