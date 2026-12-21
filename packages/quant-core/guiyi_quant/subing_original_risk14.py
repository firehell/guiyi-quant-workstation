"""Source-scoped risk arithmetic for the 2026-11-08 one-lot research definition."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, ROUND_FLOOR

from .subing_inputs import ExecutionFacts
from .subing_one_lot import POLICY as ONE_LOT, planned_loss
from .subing_original_sizing import RiskBudget, TechnicalStop, plan_position


POLICY = 'subing_original_risk14_nov08_research_audit_v1'
TRADE_BUDGET = Decimal(ONE_LOT['trade_loss_budget'])
DAY_BUDGET = Decimal(ONE_LOT['daily_loss_budget'])
STREAK_TRIGGER = ONE_LOT['loss_streak_trigger']


def _finite(value):
    return isinstance(value, Decimal) and value.is_finite()


def _positive(value):
    return _finite(value) and value > 0


def _aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def affordable_distance(budget: Decimal, *, lots: int, multiplier: Decimal, tick: Decimal) -> Decimal:
    """Convert CNY to the largest whole-tick quote distance, before costs."""
    if not all(_positive(x) for x in (budget, multiplier, tick)) or type(lots) is not int or lots < 1:
        raise ValueError('RISK14_DISTANCE_UNITS')
    ticks = (budget / (lots * multiplier * tick)).to_integral_value(rounding=ROUND_FLOOR)
    return ticks * tick


@dataclass(frozen=True, slots=True)
class StopReview:
    status: str
    approved_lots: int
    stop: Decimal | None = None
    estimate: Decimal | None = None


def review_one_lot_stop(
    *, planned_entry: Decimal, side: str, stop: TechnicalStop | None, facts: ExecutionFacts,
    facts_known_at: datetime, decision_at: datetime, budget_known_at: datetime, slippage_ticks: int,
) -> StopReview:
    """Check a supplied technical anchor. An entry forecast and available capital are separate inputs."""
    if (not _positive(planned_entry) or any(not _aware(x) for x in (facts_known_at, decision_at, budget_known_at))
            or max(facts_known_at, budget_known_at) > decision_at or not facts.source_id.strip()):
        return StopReview('WAIT_KNOWN_RISK_INPUTS', 0)
    if facts.physical_contract[:-4] != 'JM' or type(slippage_ticks) is not int or slippage_ticks < 1:
        return StopReview('WAIT_REVIEW_SCOPE_OR_EXECUTION_PROFILE', 0)
    if (stop is None or (stop.frequency, stop.side) != ('30m', side)
            or not _aware(stop.confirmed_at) or not _aware(stop.bar_end)):
        return StopReview('WAIT_TECHNICAL_STOP', 0)
    try:
        plan_position(contract=facts.physical_contract, frequency=stop.frequency, side=stop.side,
                      trading_day=facts.trading_day, decision_at=decision_at, entry_reference=planned_entry,
                      multiplier=facts.multiplier,
                      budget=RiskBudget(TRADE_BUDGET, facts.trading_day, budget_known_at, '2026-11-08:A-D05'),
                      stop=stop)
    except ValueError:
        return StopReview('WAIT_TECHNICAL_STOP', 0)
    estimate = planned_loss(planned_entry, stop.price, stop.side, facts, slippage_ticks)
    if estimate is None:
        return StopReview('WAIT_EXECUTION_ESTIMATE', 0, stop.price)
    if estimate > TRADE_BUDGET:
        return StopReview('SKIP_STOP_COST_OVER_BUDGET', 0, stop.price, estimate)
    return StopReview('ONE_LOT_WITHIN_PLAN_BUDGET', 1, stop.price, estimate)


def daily_limit(start_equity: Decimal, equity: Decimal) -> tuple[Decimal, bool]:
    """Use the fixed trusted session-start equity, with fees already in the ledger."""
    if not _positive(start_equity) or not _finite(equity):
        raise ValueError('RISK14_EQUITY_UNPROVEN')
    net = equity - start_equity
    return net, net <= -DAY_BUDGET


def closed_round_net(*, side, entry, exit, multiplier, open_fee, close_fee):
    """One lot only. Actual simulated prices already include execution slippage."""
    if (side not in ('LONG', 'SHORT') or not all(_positive(x) for x in (entry, exit, multiplier))
            or not all(_finite(x) and x >= 0 for x in (open_fee, close_fee))):
        raise ValueError('RISK14_ROUND_UNPROVEN')
    gross = (exit - entry) * (1 if side == 'LONG' else -1) * multiplier
    return gross, gross - open_fee - close_fee


def updated_streak(prior: int, closed_net: Decimal) -> int:
    if type(prior) is not int or prior < 0 or not _finite(closed_net):
        raise ValueError('RISK14_CLOSED_LOSS_UNPROVEN')
    return prior + 1 if closed_net < 0 else 0


def resume_evidence(*, pause_day, day, regime, side, pause_at, signal_at, decision_at,
                    bars_after_signal, accepted_open, exit_reconciled) -> bool:
    """Validate an observed restart on this candidate's existing 0–5 bar signal window."""
    return (
        type(pause_day) is date and type(day) is date and pause_day < day
        and (regime, side) in (('TREND_UP', 'LONG'), ('TREND_DOWN', 'SHORT'))
        and all(_aware(x) for x in (pause_at, signal_at, decision_at)) and pause_at < signal_at <= decision_at
        and type(bars_after_signal) is int and 0 <= bars_after_signal <= 5
        and accepted_open is True and exit_reconciled is True
    )
