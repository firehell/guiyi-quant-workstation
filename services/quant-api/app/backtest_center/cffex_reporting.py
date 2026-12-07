"""Daily order submission fees for one native CFFEX futures account."""

from datetime import date
from decimal import Decimal

from .errors import BacktestError

TIERED_FROM = date(2026, 6, 1)
POLICY = "cffex_contract_daily_order_reporting_2026_23_v1"
OPENING_LIMIT_POLICY = "cffex_index_gross_open_500_v1"
EVENT_ERROR = "CFFEX_REPORTING_EVENT_UNVERIFIED"
SETTLEMENT_ERROR = "CFFEX_REPORTING_SETTLEMENT_UNVERIFIED"


def reporting_fee(day: date, messages: int, filled_orders: int) -> Decimal:
    if not 0 <= filled_orders <= messages:
        raise BacktestError(EVENT_ERROR)
    if day < TIERED_FROM:
        return Decimal(messages)
    # OTR > 2 without float rounding. A contract with no fills uses denominator 1.
    high_ratio = messages > 3 * max(1, filled_orders)
    second = min(max(messages - 2_000, 0), 2_000)
    third = min(max(messages - 4_000, 0), 4_000)
    fourth = max(messages - 8_000, 0)
    return Decimal((2 * second + 6 * third + 8 * fourth) if high_ratio else (4 * third + 6 * fourth))


class ReportingFees:
    def __init__(self, contracts):
        self.contracts = frozenset(contracts)
        self.orders = set()
        self.cancels = set()
        self.filled = set()
        self.settled_day = date.min
        self.pending = None
        self.expected_native_total = Decimal(0)
        self.native_charged = False
        self.minimum_cash_after_reserve = None

    def submit(self, day, contract, order_id):
        key = day, contract, order_id
        if day <= self.settled_day or contract not in self.contracts or not order_id or key in self.orders:
            raise BacktestError(EVENT_ERROR)
        self.orders.add(key)

    def cancel(self, day, contract, order_id):
        key = day, contract, order_id
        if key not in self.orders or key in self.cancels:
            raise BacktestError(EVENT_ERROR)
        self.cancels.add(key)

    def trade(self, day, contract, order_id):
        key = day, contract, order_id
        if key not in self.orders or key in self.cancels:
            raise BacktestError(EVENT_ERROR)
        self.filled.add(key)

    def verify_intraday_cash(self, day, cash):
        if day >= TIERED_FROM:
            return
        # The legacy fixed cost was charged intraday. Prove that delaying the
        # native cash posting to settlement cannot change order admission.
        remaining = Decimal(str(cash)) - len(self.orders) - len(self.cancels)
        if not remaining.is_finite() or remaining < 0:
            raise BacktestError("CFFEX_REPORTING_INTRADAY_CASH_UNVERIFIED")
        if self.minimum_cash_after_reserve is None or remaining < self.minimum_cash_after_reserve:
            self.minimum_cash_after_reserve = remaining

    def bind(self, account):
        if account.management_fees != 0:
            raise BacktestError(SETTLEMENT_ERROR)
        # Plus exposes a settlement fee callback. Only this replay uses its
        # fee slot, with the value supplied by native exchange-order events.
        account.register_management_fee_calculator(self.native_daily_charge)
        account.set_management_fee_rate(1.0)

    def prepare(self, day):
        if (self.pending is not None or day <= self.settled_day
                or any(d != day for d, _, _ in self.orders)):
            raise BacktestError(SETTLEMENT_ERROR)
        amounts, details = {}, {}
        for contract in sorted({code for _, code, _ in self.orders}):
            submitted = sorted(order_id for _, code, order_id in self.orders if code == contract)
            canceled = sorted(order_id for _, code, order_id in self.cancels if code == contract)
            filled = sorted(order_id for _, code, order_id in self.filled if code == contract)
            fee = reporting_fee(day, len(submitted) + len(canceled), len(filled))
            amounts[contract] = fee
            details[contract] = {"submission_ids": submitted, "cancellation_ids": canceled,
                                 "orders_with_fills": len(filled), "filled_order_ids": filled, "fee": str(fee)}
        self.pending = sum(amounts.values(), Decimal(0))
        self.settled_day = day
        self.orders.clear()
        self.cancels.clear()
        self.filled.clear()
        return amounts, details

    def native_daily_charge(self, account, rate):
        if (self.pending is None or self.native_charged or rate != 1.0
                or Decimal(str(account.management_fees)) != self.expected_native_total):
            raise BacktestError(SETTLEMENT_ERROR)
        self.native_charged = True
        self.expected_native_total += self.pending
        return float(self.pending)

    def confirm(self, account):
        if not self.native_charged or Decimal(str(account.management_fees)) != self.expected_native_total:
            raise BacktestError(SETTLEMENT_ERROR)
        self.native_charged = False
        self.pending = None
        self.minimum_cash_after_reserve = None
