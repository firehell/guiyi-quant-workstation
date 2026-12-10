"""The preregistered close-channel model. All prices and money are Decimal."""
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_reconcile import candidate_quote


@dataclass(frozen=True)
class Bar:
    end: datetime
    known: datetime
    high: Decimal
    low: Decimal
    close: Decimal


@dataclass(frozen=True)
class Signal:
    bar: Bar
    entry: int
    exit_long: bool
    exit_short: bool
    atr: Decimal


class Channel:
    def __init__(self, entry=20, exit_period=10):
        self.entry, self.exit = entry, exit_period
        self.history = deque(maxlen=max(entry, exit_period, 20))
        self.ranges = deque(maxlen=20)

    def push(self, bar):
        if bar.known < bar.end or not 0 < bar.low <= bar.close <= bar.high:
            raise BacktestError("DONCHIAN_BAR_INVALID")
        if self.history:
            prev = self.history[-1]
            if bar.end <= prev.end or bar.known < prev.known:
                raise BacktestError("DONCHIAN_SIGNAL_CLOCK_INVALID")
            self.ranges.append(max(bar.high-bar.low, abs(bar.high-prev.close), abs(bar.low-prev.close)))
        signal = None
        if len(self.history) == self.history.maxlen and len(self.ranges) == 20:
            history = list(self.history)
            above = bar.close > max(row.high for row in history[-self.entry:])
            below = bar.close < min(row.low for row in history[-self.entry:])
            signal = Signal(bar, int(above)-int(below),
                            bar.close < min(row.low for row in history[-self.exit:]),
                            bar.close > max(row.high for row in history[-self.exit:]),
                            sum(self.ranges)/20)
        self.history.append(bar)
        return signal


def size(equity, cash, atr, multiplier, unit_requirement, limits, opened):
    minimum, maximum, daily = limits
    if min(equity, cash, atr, multiplier, unit_requirement) <= 0:
        return 0
    quantity = min(int(equity*Decimal("0.005")/(2*atr*multiplier)), int(cash/unit_requirement),
                   maximum, daily-opened)
    return quantity if quantity >= minimum else 0


def quote(minute, terms, tick, slippage, buying):
    price, blocked = candidate_quote(minute, terms, tick, slippage, buying=buying)
    if minute.open % tick or price % tick or not terms.limit_down <= minute.open <= terms.limit_up:
        raise BacktestError("DONCHIAN_INVALID_QUOTE_GRID_OR_DAY_RANGE")
    if not blocked and not minute.low <= price <= minute.high:
        blocked = "SLIPPAGE_OUTSIDE_MINUTE_RANGE"
    return price, blocked
