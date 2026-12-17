"""BD + Luyao V1. One state per physical segment; only confirmed fills establish risk."""
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR

from .bd_strategy import ACCOUNT_FLOOR, BDAccount, BDDecision, BDStrategy
from .compute import CompletedBar, PatternEngine, SeriesIdentity
from .compute.contracts import require_aware
from .compute.patterns import PatternEvent, PatternState
from .luyao_mechanical import ConfirmedPivots
from .luyao_strategy import anchor_side

STRATEGY_ID = "bd_luyao"
FORMULA_VERSION = "bd_luyao_trend_30m_v1"
PROFILE_ID = "bd_luyao_v1"
RISK_VERSION = "bd_luyao_anchor_1pct_v1"
POSITION_VERSION = "bd_luyao_dual_1r_2r_v1"
WARMUP_BARS = 120
RISK_SHARE = Decimal("0.01")
ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class Costs:
    """Per-lot estimates from the engine. At execution the quote already includes entry slippage."""
    open_fee: Decimal
    close_fee: Decimal
    slippage_ticks: int

    def __post_init__(self):
        if (not all(isinstance(v, Decimal) and v.is_finite() and v >= 0 for v in (self.open_fee, self.close_fee))
                or type(self.slippage_ticks) is not int or self.slippage_ticks < 0):
            raise ValueError("BD_LUYAO_COST_INVALID")


class AnchorBook:
    """Keep only still-valid events. Project sloped boundaries at the decision index."""

    def __init__(self, identity):
        self.engine = PatternEngine(identity)
        self.pivots = ConfirmedPivots()
        self.active: dict[str, tuple[str, PatternEvent]] = {}
        self.index = -1

    def advance(self, bar):
        frame = self.engine.advance(bar)
        if frame.point.status in ("INVALID", "UNKNOWN", "ERROR") or frame.point.available_at > bar.available_at:
            raise ValueError(frame.point.diagnostic or "BD_LUYAO_PREFIX_UNAVAILABLE")
        self.index += 1
        self.pivots.advance(bar)
        for event in frame.events:
            # A trend line crossing cancels the touch immediately, before a reverse retest.
            if event.state in (PatternState.INVALID, PatternState.BREAKOUT):
                self.active.pop(event.pattern_id, None)
            side = anchor_side(event)
            if side is not None:
                self.active[event.pattern_id] = (side, event)

    def select(self, side, close):
        levels = [(e, Decimal(str(e.boundary.price_at(self.index))))
                  for direction, e in self.active.values() if direction == side]
        if not levels:
            return None
        latest = max(e.available_at for e, _ in levels)
        return min(((e, level) for e, level in levels if e.available_at == latest),
                   key=lambda item: (abs(close - item[1]), item[0].pattern_id))


def _name(side):
    return "LONG" if side == 1 else "SHORT"


def structure_stop(anchor, tick, side):
    rounding = ROUND_FLOOR if side == 1 else ROUND_CEILING
    return ((anchor / tick).to_integral_value(rounding=rounding) - side) * tick


@dataclass(slots=True)
class _Position:
    side: int
    initial_stop: Decimal
    budget: Decimal
    entry: Decimal = ZERO
    filled: int = 0
    breakeven: bool = False
    target_reached: bool = False

    @property
    def stop(self):
        return self.entry if self.breakeven else self.initial_stop

    def level(self, multiple):
        return self.entry + multiple * (self.entry - self.initial_stop)


class FusionStrategy(BDStrategy):
    """A=BD, C=anchor, D=anchor risk, E=+1R, F=+2R. B is the independent Luyao baseline."""

    def __init__(self, identity: SeriesIdentity, tick: Decimal, multiplier: int,
                 stage: str = "F", direction: str = "BOTH"):
        super().__init__()
        if (identity.frequency != "30m" or stage not in ("A", "C", "D", "E", "F")
                or direction not in ("BOTH", "LONG", "SHORT") or not isinstance(tick, Decimal)
                or not tick.is_finite() or tick <= 0 or multiplier <= 0):
            raise ValueError("BD_LUYAO_PROFILE_INVALID")
        self.tick, self.multiplier = tick, multiplier
        self.stage, self.direction = stage, direction
        self.risk_enabled = stage in ("D", "E", "F")
        self.anchors = AnchorBook(identity)
        self.trace: dict = {}
        self._position: _Position | None = None
        self._last_minute = None
        self._costs = None

    @property
    def halted(self):
        return self._halt

    @halted.setter
    def halted(self, value):
        self._halt = self._halt or bool(value)

    @property
    def protection(self):
        p = self._position
        if not p:
            return {}
        info = dict(initial_stop=str(p.initial_stop), stop=str(p.stop), risk_budget=str(p.budget))
        if p.filled:
            info.update(entry_price=str(p.entry), one_r=str(p.level(1)), two_r=str(p.level(2)),
                        breakeven=p.breakeven, target_reached=p.target_reached)
        return info

    def _capacity(self, account, price, costs, *, at_open):
        p = self._position
        slip = self.tick * costs.slippage_ticks * self.multiplier
        distance = p.side * (price - p.stop)
        if distance <= 0:
            return 0, ZERO
        unit = distance * self.multiplier + costs.open_fee + costs.close_fee + slip * (1 if at_open else 2)
        current = account.core_qty + account.tactical_qty
        # Subtract the whole move back to protection. Marked gains cannot enlarge the budget.
        existing = max(ZERO, current * (distance * self.multiplier + slip) - account.trade_net_profit)
        risk = max(ZERO, min(p.budget, account.equity * RISK_SHARE) - existing)
        available = max(0, account.capacity(p.side) - current)
        return min(int(risk // unit), available), unit

    def _size(self, account, price, costs, *, at_open=False):
        lots, unit = self._capacity(account, price, costs, at_open=at_open)
        if not at_open:
            self.trace.update(risk_per_lot=str(unit), remaining_capacity=lots)
        if account.side:
            return min(lots, max(0, account.core_qty // 2 - account.tactical_qty))
        return max(1, lots * 2 // 3) if lots else 0

    def _core_target(self, bar, account, side, reason):
        name = _name(side)
        obstacle = self.anchors.pivots.nearest(bar.close, name)
        self.trace = dict(direction=name, bd_signal=reason, input_prefix_digest=self.anchors.engine.prefix_digest,
                          reference_obstacle=str(obstacle) if obstacle is not None else None)
        if self.direction not in ("BOTH", name):
            self.trace["reason"] = "DIRECTION_EXCLUDED"
            return 0
        if self.stage != "A":
            selected = self.anchors.select(name, bar.close)
            if selected is None:
                self.trace["reason"] = "NO_VALID_ANCHOR"
                return 0
            event, anchor = selected
            stop = structure_stop(anchor, self.tick, side)
            self.trace.update(pattern_id=event.pattern_id, pattern_kind=event.geometry.kind,
                              anchor_price=str(anchor), anchor_at=event.bar_end.isoformat(),
                              anchor_available_at=event.available_at.isoformat(),
                              trigger="TOUCH" if event.reason == "TOUCH" else event.state.value)
            if stop <= 0 or side * (bar.close - stop) <= 0:
                self.trace["reason"] = "INVALID_STOP_DIRECTION"
                return 0
        if self.risk_enabled:
            self._position = _Position(side, stop, account.equity * RISK_SHARE)
            self.trace.update(self.protection)
            qty = self._size(account, bar.close, self._costs)
        else:
            qty = super()._core_target(bar, account, side, reason)
        if not qty:
            self.trace["reason"] = "INSUFFICIENT_CAPACITY"
        return qty

    def submission_snapshot(self):
        """Freeze protection before the submission minute's own H/L becomes available."""
        from copy import copy

        frozen = copy(self)
        frozen._position = copy(self._position)
        return frozen

    def recheck(self, decision: BDDecision, account: BDAccount, price: Decimal, costs: Costs) -> str | None:
        """Reject an unsafe pending open/add at the executable quote. Never reprice a fill."""
        side = decision.side
        if self.halted or account.equity <= account.initial_capital * ACCOUNT_FLOOR:
            return "ACCOUNT_FLOOR"
        if not side or account.side not in (0, side):
            return "POSITION_CHANGED"
        if account.side and account.core_net_profit <= 0:
            return "BD_ADD_PROFIT_LOST_AT_OPEN"
        if decision.core_target + decision.tactical_target > account.capacity(side):
            return "MARGIN_LIMIT_AT_OPEN"
        if not self.risk_enabled:
            if decision.core_target > account.capacity(side) // 2 and not account.side:
                return "CORE_MARGIN_LIMIT_AT_OPEN"
            return None
        p = self._position
        if (not p or p.side != side or p.target_reached or side * (price - p.stop) <= 0
                or (self.stage == "F" and account.side and side * (price - p.level(2)) >= 0)):
            return "INVALID_PROTECTION_AT_OPEN"
        target = decision.tactical_target - account.tactical_qty if account.side else decision.core_target
        if target <= 0 or target > self._size(account, price, costs, at_open=True):
            return "RISK_LIMIT_AT_OPEN"
        return None

    def on_fill(self, sleeve: str, side: int, price: Decimal, quantity: int, fee: Decimal):
        """OPEN fills only. A partial core entry uses the actual volume-weighted fill price."""
        if not self.risk_enabled:
            return
        p = self._position
        if (not p or p.side != side or quantity <= 0 or price <= 0 or fee < 0
                or sleeve not in ("core", "tactical") or side * (price - p.stop) <= 0):
            raise ValueError("BD_LUYAO_OPEN_FILL_INVALID")
        if sleeve == "core":
            p.entry = (p.entry * p.filled + price * quantity) / (p.filled + quantity)
            p.filled += quantity
        elif not p.filled or p.target_reached:
            raise ValueError("BD_LUYAO_TACTICAL_FILL_INVALID")
        self.trace.update(self.protection)

    def _finish(self, decision):
        if decision:
            self.trace.update(reason=decision.reason, **self.protection)
        return decision

    def on_bar(self, bar: CompletedBar, account: BDAccount | None, costs: Costs | None = None):
        """Consume a completed 30m prefix. The caller executes strictly after bar.available_at."""
        self.trace = {}
        if self._last_end and bar.bar_end <= self._last_end:
            raise ValueError("BD_BAR_CLOCK_INVALID")
        if account is not None and self.anchors.index + 1 < WARMUP_BARS:
            raise ValueError("BD_LUYAO_WARMUP_INCOMPLETE")
        if account is not None and self.risk_enabled:
            if costs is None:
                raise ValueError("BD_LUYAO_COST_MISSING")
            if not account.side:
                self._position = None
            elif not self._position or not self._position.filled or self._position.side != account.side:
                raise ValueError("BD_LUYAO_POSITION_MISMATCH")
        self._costs = costs
        self.anchors.advance(bar)
        values = [Decimal(str(v)) for v in (bar.open, bar.high, bar.low, bar.close)]
        decision = super().on_bar(bar.bar_end, *values, account)
        if not decision or not self.risk_enabled or not account.side or not decision.side:
            return self._finish(decision)
        if decision.tactical_target > account.tactical_qty:
            if self._position.target_reached:
                self.trace.update(reason="TARGET_ALREADY_REACHED", bd_signal=decision.reason)
                return None
            add = self._size(account, values[-1], costs)
            if not add:
                self.trace.update(reason="INSUFFICIENT_CAPACITY", bd_signal=decision.reason)
                return None
            decision = replace(decision, tactical_target=min(decision.tactical_target, account.tactical_qty + add))
        return self._finish(decision)

    def on_minute(self, end: datetime, high: Decimal, low: Decimal, account: BDAccount):
        """The prior stop wins an ambiguous minute. A new stop acts on subsequent bars only."""
        self.trace = {}
        require_aware(end)
        if self._last_minute is not None and end <= self._last_minute:
            raise ValueError("BD_LUYAO_MINUTE_CLOCK_INVALID")
        if not 0 < low <= high:
            raise ValueError("BD_LUYAO_MINUTE_PRICE_INVALID")
        self._last_minute = end
        if not self.risk_enabled:
            return None
        if not account.side:
            # Between a signal and its first fill the pending stop is still needed by recheck().
            if self._position and self._position.filled:
                self._position = None
            return None
        p = self._position
        if not p or not p.filled or p.side != account.side:
            raise ValueError("BD_LUYAO_POSITION_MISMATCH")
        if account.equity <= account.initial_capital * ACCOUNT_FLOOR:
            self._halt = True
            self._exit_reason = "ACCOUNT_FLOOR"
        adverse, favorable = (low, high) if p.side == 1 else (high, low)
        if not self._exit_reason and p.side * (adverse - p.stop) <= 0:
            self._exit_reason = "BREAKEVEN_STOP" if p.breakeven else "STRUCTURE_STOP"
        if self._exit_reason:
            return self._finish(self._exit(account, self._exit_reason))
        if self.stage in ("E", "F") and not p.breakeven and p.side * (favorable - p.level(1)) >= 0:
            p.breakeven = True
            self.trace.update(reason="MOVE_TO_BREAKEVEN", **self.protection)
        if self.stage == "F" and p.side * (favorable - p.level(2)) >= 0 and not p.target_reached:
            p.target_reached = True
            self.trace.update(reason="TWO_R_REACHED", **self.protection)
        if p.target_reached and account.tactical_qty:
            return self._finish(BDDecision(p.side, account.core_qty, 0, "TWO_R_TRIM"))
        return None
