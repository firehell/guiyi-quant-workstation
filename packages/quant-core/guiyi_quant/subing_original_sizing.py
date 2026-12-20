"""Evidence-bound nominal position sizing for SuBing Original research."""

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
import re
from typing import Literal

from .subing_original.entry import FREQUENCIES
from .subing_original_position_v2 import StopRiskSize, size_from_stop_risk


POLICY = 'subing_original_initial_stop_sizing_v1'
Side = Literal['LONG', 'SHORT']
_PHYSICAL_CONTRACT = re.compile(r'[A-Z]+[0-9]{1,2}(?:0[1-9]|1[0-2])')


@dataclass(frozen=True, slots=True)
class RiskBudget:
    amount: Decimal
    trading_day: date
    confirmed_at: datetime
    source_identity: str


@dataclass(frozen=True, slots=True)
class TechnicalStop:
    contract: str
    frequency: str
    side: Side
    price: Decimal
    bar_end: datetime
    confirmed_at: datetime
    source_identity: str


@dataclass(frozen=True, slots=True)
class InitialRiskPlan:
    contract: str
    frequency: str
    side: Side
    trading_day: date
    decision_at: datetime
    entry_reference: Decimal
    multiplier: Decimal
    budget: RiskBudget
    stop: TechnicalStop
    nominal_size: StopRiskSize
    policy: str = POLICY


def _aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def _price(value):
    return isinstance(value, Decimal) and value.is_finite() and value > 0


def plan_position(
    *, contract: str, frequency: str, side: Side, trading_day: date, decision_at: datetime,
    entry_reference: Decimal, multiplier: Decimal, budget: RiskBudget, stop: TechnicalStop,
) -> InitialRiskPlan:
    """Size a supplied technical anchor on a physical contract.

    The caller supplies the already verified, same-contract reference price and
    multiplier available at the decision clock. This pure calculation validates
    their numeric domain; market provenance, fees, slippage and allocation are
    checked by their respective callers.
    """
    if (
        not isinstance(contract, str) or _PHYSICAL_CONTRACT.fullmatch(contract) is None
        or frequency not in FREQUENCIES or side not in ('LONG', 'SHORT')
        or type(trading_day) is not date or not _aware(decision_at)
        or not _price(entry_reference) or not _price(multiplier)
    ):
        raise ValueError('ORIGINAL_INITIAL_SIZING_IDENTITY')
    if (
        not isinstance(budget, RiskBudget) or not budget.source_identity.strip()
        or type(budget.trading_day) is not date or budget.trading_day != trading_day
        or not _aware(budget.confirmed_at) or budget.confirmed_at > decision_at
    ):
        raise ValueError('ORIGINAL_INITIAL_SIZING_BUDGET_UNPROVEN')
    if (
        not isinstance(stop, TechnicalStop) or not stop.source_identity.strip()
        or (stop.contract, stop.frequency, stop.side) != (contract, frequency, side)
        or not _aware(stop.bar_end) or not _aware(stop.confirmed_at)
        or not stop.bar_end <= stop.confirmed_at <= decision_at or not _price(stop.price)
        or (entry_reference <= stop.price if side == 'LONG' else entry_reference >= stop.price)
    ):
        raise ValueError('ORIGINAL_INITIAL_SIZING_STOP_UNPROVEN')
    size = size_from_stop_risk(
        risk_budget=budget.amount, stop_distance=abs(entry_reference - stop.price), multiplier=multiplier,
    )
    return InitialRiskPlan(contract, frequency, side, trading_day, decision_at, entry_reference, multiplier, budget, stop, size)
