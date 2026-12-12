"""Original offline position sizing from a planned stop and an explicit risk budget."""

from dataclasses import dataclass
from decimal import Decimal

POLICY = 'subing_original_stop_risk_position_v2'


@dataclass(frozen=True, slots=True)
class StopRiskSize:
    quantity: int
    stop_loss_per_lot: Decimal
    planned_stop_loss: Decimal
    risk_budget: Decimal
    policy: str = POLICY


def size_from_stop_risk(*, risk_budget: Decimal, stop_distance: Decimal, multiplier: Decimal) -> StopRiskSize:
    """Compute the whole-lot ceiling for the nominal stop-loss budget."""
    if not all(isinstance(value, Decimal) and value.is_finite()
               for value in (risk_budget, stop_distance, multiplier)):
        raise ValueError('ORIGINAL_STOP_RISK_INPUT_INVALID')
    if risk_budget < 0 or stop_distance <= 0 or multiplier <= 0:
        raise ValueError('ORIGINAL_STOP_RISK_INPUT_INVALID')
    loss_per_lot = stop_distance * multiplier
    quantity = int(risk_budget // loss_per_lot)
    return StopRiskSize(quantity, loss_per_lot, quantity * loss_per_lot, risk_budget)


def first_reduction_quantity(position_quantity: int) -> int | None:
    """Give the exact first quarter when it is a whole lot; leave other cases unresolved."""
    if type(position_quantity) is not int or position_quantity <= 0:
        raise ValueError('ORIGINAL_REDUCTION_QUANTITY_INVALID')
    quantity, remainder = divmod(position_quantity, 4)
    return None if remainder else quantity
