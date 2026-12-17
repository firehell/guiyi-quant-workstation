"""BD lecture 30-minute research policy. One instance per physical contract/run."""

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from math import isfinite

from .compute.tdx_bands import tdx_stream

STRATEGY_ID = "bd_dual_tranche"
FORMULA_VERSION = "bd_dual_tranche_30m_v1"
PROFILE_ID = "bd_lecture_research_v1"
MARGIN_SHARE = Decimal("0.20")
ACCOUNT_FLOOR = Decimal("0.80")
TRADE_LOSS_LIMIT = Decimal("0.15")


@dataclass(frozen=True)
class BDAccount:
    """All money and quantities are marked at the signal close, from confirmed fills."""

    initial_capital: Decimal
    equity: Decimal
    core_qty: int
    tactical_qty: int
    side: int
    core_net_profit: Decimal
    trade_net_profit: Decimal
    trade_start_equity: Decimal | None
    long_margin_per_lot: Decimal
    short_margin_per_lot: Decimal

    def __post_init__(self):
        amounts = (self.initial_capital, self.equity, self.core_net_profit, self.trade_net_profit,
                   self.long_margin_per_lot, self.short_margin_per_lot)
        if not all(isinstance(x, Decimal) and x.is_finite() for x in amounts):
            raise ValueError("BD_ACCOUNT_VALUE_INVALID")
        if min(self.initial_capital, self.long_margin_per_lot, self.short_margin_per_lot) <= 0:
            raise ValueError("BD_CAPITAL_OR_MARGIN_INVALID")
        if type(self.side) is not int or self.side not in (-1, 0, 1):
            raise ValueError("BD_POSITION_INVALID")
        if any(type(q) is not int or q < 0 for q in (self.core_qty, self.tactical_qty)):
            raise ValueError("BD_QUANTITY_INVALID")
        if bool(self.side) != bool(self.core_qty + self.tactical_qty):
            raise ValueError("BD_POSITION_INCONSISTENT")
        if self.side and (not isinstance(self.trade_start_equity, Decimal)
                          or not self.trade_start_equity.is_finite() or self.trade_start_equity <= 0):
            raise ValueError("BD_TRADE_START_EQUITY_MISSING")

    def capacity(self, side: int) -> int:
        margin = self.long_margin_per_lot if side > 0 else self.short_margin_per_lot
        return int(max(self.equity, Decimal(0)) * MARGIN_SHARE // margin)


@dataclass(frozen=True)
class BDDecision:
    side: int
    core_target: int
    tactical_target: int
    reason: str


@dataclass(frozen=True)
class _Frame:
    high: Decimal
    low: Decimal
    close: Decimal
    top: Decimal
    bottom: Decimal
    upper: Decimal
    lower: Decimal
    marker: int
    flip: int

    @property
    def width(self):
        return self.upper - self.lower


class BDStrategy:
    """Advance only on completed 30m bars. Warmup advances indicators without entries."""

    def __init__(self):
        self._band = tdx_stream("bdma", 20)
        self._bd = tdx_stream("bd", 28)
        self._history: deque[_Frame] = deque(maxlen=6)
        self._last_sign = 0
        self._last_end = None
        self._halt = False
        self._gap_side = 0
        self._exit_reason = None
        self._special_side = 0
        self._extreme = None
        self._trim_request = None
        self._refill_price = None
        self._prior_tactical = 0
        self._second_filled = False

    def on_bar(self, end, open, high, low, close, account: BDAccount | None = None) -> BDDecision | None:
        if not isinstance(end, datetime) or end.utcoffset() is None or (self._last_end is not None and end <= self._last_end):
            raise ValueError("BD_BAR_CLOCK_INVALID")
        if (not all(isinstance(v, Decimal) and v.is_finite() for v in (open, high, low, close))
                or not 0 < low <= min(open, close) <= max(open, close) <= high):
            raise ValueError("BD_BAR_PRICE_INVALID")
        self._last_end = end
        top, bottom, upper, lower, marker, _ = self._band.update(float(high), float(low), float(close))
        bd, = self._bd.update(float(close))
        flip = 0
        if isfinite(bd) and bd != 0:
            sign = 1 if bd > 0 else -1
            if self._last_sign and self._last_sign != sign:
                flip = sign
            self._last_sign = sign
        if account is not None:
            self._observe_account(account)
        if not all(map(isfinite, (top, bottom, upper, lower, bd))):
            self._history.clear()
            return self._exit(account, self._exit_reason) if account and self._exit_reason else None
        frame = _Frame(high, low, close, *(Decimal(str(v)) for v in (top, bottom, upper, lower)), int(marker), flip)
        result = self._decide(frame, account) if account is not None else None
        self._history.append(frame)
        return result

    def _observe_account(self, account):
        if account.equity <= account.initial_capital * ACCOUNT_FLOOR:
            self._halt = True
        if not account.side:
            self._exit_reason = self._refill_price = self._trim_request = None
            self._prior_tactical = 0
            self._second_filled = False
            return
        if account.tactical_qty > self._prior_tactical:
            self._second_filled = True
            self._refill_price = None
        if self._trim_request is not None and account.tactical_qty < self._prior_tactical:
            self._refill_price = self._trim_request
        self._trim_request = None
        self._prior_tactical = account.tactical_qty
        if self._halt:
            self._exit_reason = "ACCOUNT_FLOOR"
        elif account.trade_net_profit <= -account.trade_start_equity * TRADE_LOSS_LIMIT:
            self._exit_reason = "TRADE_LOSS_LIMIT"

    @staticmethod
    def _exit(account, reason):
        return BDDecision(0, 0, 0, reason) if account.side else None

    def _breakout(self, bar, side):
        if len(self._history) < 2:
            return False
        previous = self._history[-1]
        outside = bar.close > bar.upper if side == 1 else bar.close < bar.lower
        # Rapid expansion or a release from the narrowest of the six preceding bars.
        if not outside or previous.width <= 0 or bar.width <= previous.width:
            return False
        rapid = bar.upper > previous.upper and bar.lower < previous.lower and bar.width >= previous.width * Decimal("1.25")
        squeeze = len(self._history) == 6 and previous.width == min(h.width for h in self._history)
        return rapid or squeeze

    def _entry(self, bar):
        if len(self._history) < 6 or self._halt:
            return 0, ""
        previous = self._history[-1]
        long = previous.close <= previous.bottom and bar.close > bar.bottom
        short = previous.close >= previous.top and bar.close < bar.top
        gap_long = previous.close <= previous.top and bar.low > max(previous.high, previous.top) and bar.close > bar.top
        choppy = (
            sum(h.bottom <= h.close <= h.top for h in self._history) >= 3
            or sum(bool(h.flip) for h in self._history) >= 2
        )
        if choppy:
            long = bar.close > max(h.close for h in self._history) and bar.close > bar.top
            short = bar.close < min(h.close for h in self._history) and bar.close < bar.bottom
            gap_long = gap_long and long
        if gap_long:
            return 1, "GAP_UP"
        if long:
            return 1, "RANGE_BREAK" if choppy else "CROSS_LOWER"
        if short:
            return -1, "RANGE_BREAK" if choppy else "CROSS_UPPER"
        return 0, ""

    def _core_target(self, bar, account, side, reason):
        return account.capacity(side) // 2

    def _decide(self, bar, account):
        if not account.side:
            self._special_side = 0
            self._extreme = None
            self._gap_side = 0
            side, reason = self._entry(bar)
            if side:
                core = self._core_target(bar, account, side, reason)
                if core:
                    self._gap_side = side if reason == "GAP_UP" else 0
                    if self._breakout(bar, side):
                        self._special_side = side
                        self._extreme = bar.high if side == 1 else bar.low
                    return BDDecision(side, core, 0, reason)
            return None
        side = account.side
        if self._breakout(bar, side) and self._special_side != side:
            self._special_side = side
            self._extreme = bar.high if side == 1 else bar.low
        special = self._special_side == side
        tight_stop = special or self._gap_side == side
        stop = (bar.top if tight_stop else bar.bottom) if side == 1 else (bar.bottom if tight_stop else bar.top)
        if side * (bar.close - stop) < 0:
            self._exit_reason = self._exit_reason or ("SPECIAL_BAND_EXIT" if tight_stop else "BAND_EXIT")
        if self._exit_reason:
            return self._exit(account, self._exit_reason)
        extreme = bar.high if side == 1 else bar.low
        outside_line = bar.upper if side == 1 else bar.lower
        divergence = special and side * (extreme - self._extreme) > 0 and side * (bar.close - outside_line) <= 0
        if special and side * (extreme - self._extreme) > 0:
            self._extreme = extreme
        if account.tactical_qty and (divergence or (not special and bar.marker == side)):
            self._trim_request = extreme
            return BDDecision(side, account.core_qty, 0, "BOLL_DIVERGENCE" if divergence else "RSI_TRIM")
        if account.core_net_profit <= 0 or self._halt:
            return None
        total = account.core_qty + account.tactical_qty
        capacity = account.capacity(side)
        add = min(total // 2, capacity - total, account.core_qty // 2 - account.tactical_qty)
        if add <= 0:
            return None
        refill = self._refill_price is not None and side * (bar.close - self._refill_price) > 0
        if refill or (not self._second_filled and bar.flip == side):
            return BDDecision(side, account.core_qty, account.tactical_qty + add, "REFILL" if refill else "BD_FLIP")
        return None
