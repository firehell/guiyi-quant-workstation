"""One filled position cycle. Chapter 7, pp. 136–139. No order simulation."""

from dataclasses import dataclass
from decimal import Decimal as D
from lxj_model import Model, exit_reason


class Context(Model):
    """Record the next visible obstacle at the original decision, before advancing the bar."""

    def signals(self, m, v, a, b, ma):
        signals = super().signals(m, v, a, b, ma)
        levels = (
            *self.levels,
            self.hi,
            self.lo,
            v,
            ma,
            self.sums[10] / 10,
            self.sums[50] / 50,
            self.sums[200] / 200,
        )
        for k, plan in signals.items():
            candidates = [x for x in levels if plan.side * (x - plan.target) > 0]
            self.seconds[m.end, k] = min(
                candidates, key=lambda x: plan.side * x, default=None
            )
        return signals


def initial_size(risk_unit, cash_unit, equity, free, limits, used):
    lo, cl, hi, cap = limits
    q = min(10, hi, int(equity / D(100) / risk_unit), int(free / cash_unit))
    if cap is not None:
        q = min(q, cap - used)
    return q if q >= max(lo, cl) else 0


def scale_out(initial, qty, minimum):
    chunk = max(minimum, 2 * initial // 5)
    return chunk if qty - chunk >= minimum else qty


@dataclass
class Management:
    plan: object
    initial: int
    second: D | None
    protected: bool = False
    reduced_twice: bool = False
    tests: int = 0
    separated: bool = False
    waiting: bool = False
    strong: bool = False
    additions: int = 0

    def action(
        self,
        bar,
        ma,
        prior_close,
        avg_volume,
        tolerance,
        qty,
        basis,
        minimum,
        cutoff,
        allow_add,
    ):
        s = self.plan.side
        if not self.protected:
            reason = exit_reason(self.plan, bar, ma)
            if reason == "TARGET":
                if cutoff:
                    return "SESSION_CLOSE", qty
                part = scale_out(self.initial, qty, minimum)
                return ("FIRST" if part < qty else "TARGET"), part
            return (
                (reason, qty)
                if reason
                else (("SESSION_CLOSE", qty) if cutoff else None)
            )
        edge, far = (bar.low, bar.high) if s > 0 else (bar.high, bar.low)
        if s * (edge - basis) <= 0:
            return "COST_STOP", qty
        if cutoff:
            return "SESSION_CLOSE", qty
        if s * (bar.close - ma) < 0:
            return "MA_EXIT", qty
        if (
            not self.reduced_twice
            and self.second is not None
            and s * (far - self.second) >= 0
        ):
            return "SECOND", scale_out(self.initial, qty, minimum)
        if not allow_add or self.tests >= 2:
            return
        away = (edge - ma) * s > tolerance
        if self.separated and not away:
            self.waiting = True
            self.separated = False
        rebound = (
            (bar.close - bar.open) * s > 0
            and (bar.close - prior_close) * s > 0
            and (bar.close - ma) * s > 0
        )
        loud = bar.volume > 0 and bar.volume >= D("1.5") * avg_volume
        if self.waiting and rebound:
            self.tests += 1
            self.waiting = False
            if self.tests == 1 or self.additions == 1 and self.strong and loud:
                return "ADD_" + str(self.tests), qty // 4
        if away:
            self.separated = True
            self.strong |= rebound and loud

    def filled(self, role):
        if role == "FIRST":
            self.protected = True
        elif role == "SECOND":
            self.reduced_twice = True
        elif role.startswith("ADD_"):
            self.additions += 1
            self.strong = self.waiting = self.separated = False
