"""AO2502 delivery-position rules for the January 2025 month end."""

from datetime import date, datetime, time

CONTRACT = "AO2502"
ADJUSTMENT_DAY = date(2025, 1, 27)
DELIVERY_MONTH_FIRST_DAY = date(2025, 2, 5)
AFTERNOON_OPEN = time(13, 30)
DELIVERY_MULTIPLE = 15
CLOSE_ROLE = "AO_DELIVERY_CLOSE"
COST_POLICY = "shfe_ao_dated_execution_v1"


def opening_prohibited(contract: str, day: date, at: datetime) -> bool:
    return contract == CONTRACT and day == ADJUSTMENT_DAY and at.date() == day and at.time() >= AFTERNOON_OPEN


def adjustment_required(contract: str, day: date, quantity: int) -> bool:
    return contract == CONTRACT and day == ADJUSTMENT_DAY and quantity % DELIVERY_MULTIPLE != 0


def order_quantity_valid(contract: str, day: date, quantity: int) -> bool:
    return contract != CONTRACT or day < DELIVERY_MONTH_FIRST_DAY or quantity % DELIVERY_MULTIPLE == 0
