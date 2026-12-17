"""Signed, physically settled BD/Luyao accounts on the guided native rollover path."""

from collections import deque
from datetime import datetime
from decimal import Decimal

from guiyi_quant import bd_luyao as fusion
from guiyi_quant.bd_strategy import BDDecision

from .bd_account import fee_per_lot
from .bd_native import BDRun
from .luyao_native import LuyaoLeg, LuyaoRun
from .native_plus import AVAILABILITY
from .native_products import GUIDED_PRODUCTS
from .plus_inputs import MINUTE
from .plus_reconcile import candidate_quote, metrics, text
from .rollover_trial import _require


def select_run(snapshot, study, config):
    stage, direction = ("F", "BOTH") if study is None else (study["stage"], study["direction"])
    _require(stage in tuple("ABCDEFGHI") and direction in ("BOTH", "LONG", "SHORT")
             and (stage == "F" or direction == "BOTH")
             and (study is None or config.sample_type == "experiment"), "BD_LUYAO_PROFILE_INVALID")
    snapshot.update(fusion_stage=stage, direction=direction,
                    risk_version=fusion.RISK_VERSION if stage in "DEFGHI" else None,
                    position_version=fusion.POSITION_VERSION if stage in "FGHI" else None)
    if study:
        snapshot.update(decision_policy=f"bd_luyao_study_{stage}_{direction}_v1",
                        research_profile_id=f"bd_luyao_study_{stage}_{direction}_v1")
    return AnchorBaseline if stage == "B" else FusionRun


class AnchorLeg(LuyaoLeg):
    fusion_comparison = True


class AnchorBaseline(LuyaoRun):
    leg_type = AnchorLeg


class FilteredFusion(fusion.FusionStrategy):
    """F plus a veto of the selected first entry. Never search for a replacement anchor."""

    def __init__(self, identity, tick, multiplier, stage, direction):
        _require(stage in ("G", "H", "I") and direction == "BOTH", "BD_LUYAO_PROFILE_INVALID")
        super().__init__(identity, tick, multiplier, "F", direction)
        self.study = stage
        self.ranges = deque(maxlen=20)
        self.previous_close = None

    def on_bar(self, bar, account, costs=None):
        result = super().on_bar(bar, account, costs)
        # Update only AFTER the decision. Include warm-up and gaps within this physical leg.
        if self.previous_close is not None:
            high, low = Decimal(str(bar.high)), Decimal(str(bar.low))
            self.ranges.append(max(high, self.previous_close) - min(low, self.previous_close))
        self.previous_close = Decimal(str(bar.close))
        return result

    def _core_target(self, bar, account, side, reason):
        lots = super()._core_target(bar, account, side, reason)
        if not lots:
            return 0
        _require(len(self.ranges) == 20 and sum(self.ranges) > 0, "BD_LUYAO_TR20_UNAVAILABLE")
        prior = sum(self.ranges) / 20
        distance = side * (bar.close - Decimal(self.trace["initial_stop"]))
        breakout = self.trace["trigger"] == "BREAKOUT"
        narrow = distance < prior
        self.trace.update(prior_tr20=str(prior), stop_distance=str(distance), narrow=narrow)
        if (self.study in ("G", "I") and breakout) or (self.study in ("H", "I") and narrow):
            self.trace["reason"] = "ENTRY_FILTERED"
            self._position = None
            return 0
        return lots


class FusionLeg(LuyaoLeg):
    def build_signals(self, identity, history):
        context = self.manager.snapshot
        strategy = FilteredFusion if context["fusion_stage"] in ("G", "H", "I") else fusion.FusionStrategy
        self.strategy = strategy(
            identity, self.tick, GUIDED_PRODUCTS[self.config.product].multiplier,
            context["fusion_stage"], context["direction"],
        )
        # Warmup-only minutes precede the first native callback for dated RB and UR accounts.
        for bar in history:
            if bar.trading_day < self.engine_start:
                self.strategy.on_bar(bar, None)
        self.completed = {bar.bar_end: bar for bar in history}
        self.cycle_id = None

    def account_at(self, day, price):
        return self.witness.strategy_account(day, price, self.rates[day], self.config.commission_multiplier)

    def fees_at(self, day, price):
        def fee(effect):
            return fee_per_lot(self.rates[day], effect, price, self.multiplier, self.config.commission_multiplier)

        return fusion.Costs(fee("OPEN"), max(fee("CLOSE"), fee("CLOSE_TODAY")), self.config.slippage_ticks)

    def guard(self, at):
        minute = self.packet.minutes[at]
        day = minute.session.day
        volume = minute.volume
        for order, child, _ in self.orders.values():
            _require(child["candidate_bar_end"] == at.isoformat(), "PLUS_NATIVE_ORDER_EXPIRY_CLOCK_MISMATCH")
            price, blocked = candidate_quote(minute, self.packet.days[day], self.tick,
                                            self.config.slippage_ticks, buying=child["side"] == "BUY")
            if not blocked and child["quantity"] > volume:
                blocked = "INSUFFICIENT_CANDIDATE_VOLUME"
            if not blocked and child["position_effect"] == "OPEN":
                blocked = self.submitted.recheck(self.order_decision, self.account_at(day, price), price,
                                                 self.fees_at(day, price))
            if blocked:
                child["candidate_guard"] = blocked
                if not order.is_final():
                    self.env.broker.cancel_order(order)
            else:
                volume -= child["quantity"]

    def record_fill(self, event):
        _, child, attempt = self.orders[event.trade.order_id]
        before = self.witness.side * self.witness.quantity()
        BDRun.fill(self, event)
        row = self.fills[-1]
        row.update(role=attempt["role"], signal_available_at=attempt["signal_available_at"],
                   signal_bar_end=attempt["signal_bar_end"], positions_before={self.contract: before} if before else {},
                   positions_after=self.manager.positions())
        if child["position_effect"] == "OPEN":
            if not before:
                self.cycle_id = row["signal_id"]
            if self.index and not self.manager.rollovers[self.index - 1]["new_entry"]:
                flat_at = datetime.fromisoformat(self.manager.rollovers[self.index - 1]["old_flat_at"])
                _require(datetime.fromisoformat(row["signal_available_at"]) > flat_at,
                         "ROLLOVER_WAITING_FOR_FRESH_BUILD")
                row["role"] = "ROLL_OPEN_NEW"
            # A tactical order was committed before the next completed minute could move protection.
            receiver = self.submitted if row["sleeve"] == "tactical" else self.strategy
            receiver.on_fill(row["sleeve"], self.witness.side, Decimal(row["price"]),
                                  row["quantity"], Decimal(row["fee"]))
            row.update(self.strategy.protection)
            attempt.update(self.strategy.protection)
        elif row["role"] == "ROLL_CLOSE_OLD" and self.witness.quantity():
            row["role"] = "ROLL_PARTIAL_CLOSE_OLD"
        row["cycle_id"] = self.cycle_id
        return row

    def dispatch(self, minute):
        if self.pending is None:
            return
        attempt, decision = self.pending
        at, day = minute.end, minute.session.day
        if at <= datetime.fromisoformat(attempt["signal_available_at"]) or at + MINUTE > minute.session.end:
            return
        self.pending = None
        side = "LONG" if (self.witness.side or decision.side) > 0 else "SHORT"
        self.order_decision = decision
        self.submitted = self.strategy.submission_snapshot()
        for sleeve, target in (("tactical", decision.tactical_target), ("core", decision.core_target)):
            delta = target - self.witness.quantity(sleeve)
            if delta > 0:
                self.submit_native(minute, attempt, delta, side, "OPEN", sleeve=sleeve)
            elif delta < 0:
                for today in (False, True):
                    qty = min(-delta, sum(l.quantity for l in self.witness.lots
                                          if l.role == sleeve and (l.day == day) == today))
                    if qty:
                        self.submit_native(minute, attempt, qty, side, "CLOSE_TODAY" if today else "CLOSE",
                                           sleeve=sleeve)
                        delta += qty
                _require(delta == 0, "BD_UNMATCHED_NATIVE_EXIT")
        if not decision.side or decision.reason == "TWO_R_TRIM":
            self.pending = attempt, decision

    def drive(self, minute, active, rolling):
        at, day = minute.end, minute.session.day
        bar = self.completed.get(at)
        if not active:
            self.pending = None
            if bar:
                self.strategy.on_bar(bar, None)
            return
        if rolling:
            if not self.pending or self.pending[0]["role"] != "ROLL_CLOSE_OLD":
                switch = datetime.fromisoformat(self.manager.rollovers[self.index]["switch_at"])
                attempt = self.attempt("ROLL_CLOSE_OLD", switch, switch, minute.open)
                attempt["order_reference_available_at"] = (at - MINUTE).isoformat()
                self.pending = attempt, BDDecision(0, 0, 0, "ROLL_CLOSE_OLD")
            self.dispatch(minute)
            return
        if self.pending and not self.pending[1].side and not self.witness.quantity():
            self.pending = None
        if self.pending and self.pending[1].reason == "TWO_R_TRIM" and not self.witness.quantity("tactical"):
            self.pending = None
        self.dispatch(minute)
        if not bar and not self.witness.quantity():
            return
        account = self.account_at(day, minute.close)
        protection = None
        if minute.volume and account.side:
            protection = self.strategy.on_minute(at, minute.high, minute.low, account)
            if not protection and self.strategy.trace:
                event = self.attempt(self.strategy.trace["reason"], at, at + AVAILABILITY, minute.close)
                event.update(self.strategy.trace, cycle_id=self.cycle_id)
        trace = self.strategy.trace if protection else {}
        signal = None
        if bar:
            signal = self.strategy.on_bar(bar, account, self.fees_at(day, minute.close))
            if not protection or signal and not signal.side:
                trace = self.strategy.trace
        decision = signal if signal and not signal.side else protection or signal
        if not decision and not trace:
            return
        if self.pending and (not self.pending[1].side or not decision or decision.side):
            return
        role = decision.reason if decision else trace["reason"]
        attempt = self.attempt(role, at, at + AVAILABILITY, minute.close)
        attempt.update(trace)
        if account.side:
            attempt["cycle_id"] = self.cycle_id
        if not decision:
            return
        attempt.update(core_target=decision.core_target, tactical_target=decision.tactical_target)
        if decision.side and decision.reason != "TWO_R_TRIM" and at + 2 * MINUTE > minute.session.end:
            attempt["reason"] = "NO_SAME_SESSION_CANDIDATE"
            return
        self.pending = attempt, decision


class FusionRun(LuyaoRun):
    leg_type = FusionLeg

    def handoff(self, at, close=None):
        halted = self.legs[self.active].strategy.halted
        super().handoff(at, close)
        self.legs[self.active].strategy.halted = halted

    def result(self, native):
        result = super().result(native)
        entries = {row["native_trade_id"]: row["cycle_id"] for row in self.fills if row["position_effect"] == "OPEN"}
        totals, outstanding = {}, set()
        for trade in result["trades"]:
            cycle = entries[trade["native_entry_id"]]
            trade["cycle_id"] = cycle
            if trade["status"] == "OPEN":
                outstanding.add(cycle)
            else:
                totals[cycle] = totals.get(cycle, Decimal(0)) + Decimal(trade["net_pnl"])
        closed = [{"status": "CLOSED", "net_pnl": pnl} for cycle, pnl in totals.items() if cycle not in outstanding]
        measured = metrics(self.equity, closed, self.config.initial_capital)
        measured["trade_count"]["definition"] = "从核心仓开仓到双仓全部平仓计一次，未平仓单列"
        result["summary"].update(metrics=measured, fusion_stage=self.snapshot["fusion_stage"],
                                 direction=self.snapshot["direction"])
        return result
