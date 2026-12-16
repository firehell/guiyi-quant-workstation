"""Predeclared independent opening filters for the six-product research account.

No order resizing or liquidation. The fixed and variable risk limits use 2 ATR20
as an exposure proxy, not a hard stop or a loss bound. Settlement and streak
events are consumed only after that day is cleared.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal

from scripts.research.phase1_donchian_model import Bar, Channel
from scripts.research.htdy_portfolio import POLICIES

SECTOR = {
    "al": "metals",
    "zn": "metals",
    "ta": "chemicals",
    "ur": "chemicals",
    "oi": "oils",
    "pk": "oils",
}


def physical_atr(bars, delay):
    """Re-use the phase 1 TR contract on this physical segment, including warm-up."""
    channel = Channel()
    out = {}
    for end, _, high, low, close in bars:
        at = datetime.fromisoformat(end)
        ans = channel.push(
            Bar(
                at,
                at + timedelta(seconds=delay),
                Decimal(high),
                Decimal(low),
                Decimal(close),
            )
        )
        if ans is not None:
            out[at] = ans.atr
    return out


def opening_filter(
    policy, product, occupied, atr, qty, multiplier, prior_equity, pause, attempt
):
    if policy not in POLICIES:
        raise ValueError("UNKNOWN_HTDY_POLICY")
    if policy == "sector":
        if any(SECTOR[p] == SECTOR[product] for p in occupied):
            return "SECTOR_ALREADY_RESERVED"
    elif policy == "pause":
        if pause.remaining:
            return "PAUSED_NEW_ENTRIES"
    elif policy in ("atr_equity", "atr_fixed"):
        if atr is None or atr <= 0:
            return "ATR_UNAVAILABLE"
        limit = (
            prior_equity * Decimal("0.005")
            if policy == "atr_equity"
            else Decimal("1000")
        )
        risk = 2 * atr * qty * multiplier
        attempt.update(atr20=str(atr), estimated_risk=str(risk), risk_limit=str(limit))
        if risk > limit:
            return "MINIMUM_OVER_ATR_BUDGET"
    return None


@dataclass
class Pause:
    """Five following trading days. A sustained drawdown does not continually rearm."""

    peak: Decimal
    streak: int = 0
    remaining: int = 0
    below: bool = False

    def settle(self, equity, closed):
        self.remaining = max(0, self.remaining - 1)
        self.peak = max(self.peak, equity)
        below = equity <= self.peak * Decimal("0.90")
        reasons = []
        if below and not self.below:
            reasons.append("DAILY_DRAWDOWN_10_PERCENT")
        self.below = below
        for pnl in closed:
            self.streak = self.streak + 1 if pnl < 0 else 0
            if self.streak == 5:
                reasons.append("FIVE_CONSECUTIVE_LOSSES")
                self.streak = 0
        if reasons:
            self.remaining = 5
        return reasons
