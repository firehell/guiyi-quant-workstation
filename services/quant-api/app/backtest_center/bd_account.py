"""Independent Decimal witness for native BD fills, sleeve attribution and equity."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from .errors import BacktestError
from .plus_reconcile import ZERO, money, raw_money, text


def fee_per_lot(rates: dict, effect: str, price: Decimal, multiplier: int, scale: Decimal) -> Decimal:
    rate = rates[effect] * scale
    return rate * price * multiplier if rates["scheme"] == "BY_MONEY" else rate


@dataclass
class OpenLot:
    role: str
    side: int
    day: date
    price: Decimal
    unit_fee: Decimal
    quantity: int
    entry: dict


class BDWitness:
    def __init__(self, capital: Decimal, contract: str, multiplier: int):
        self.capital = self.realized_cash = capital
        self.contract = contract
        self.multiplier = multiplier
        self.lots: list[OpenLot] = []
        self.trades: list[dict] = []
        self.start_equity = None
        self.average = ZERO

    @property
    def side(self):
        return self.lots[0].side if self.lots else 0

    def quantity(self, role=None):
        return sum(lot.quantity for lot in self.lots if role is None or lot.role == role)

    def profit(self, lot, mark):
        return (mark - lot.price) * lot.side * lot.quantity * self.multiplier

    def equity(self, mark):
        return self.realized_cash + sum((self.profit(lot, mark) for lot in self.lots), ZERO)

    def open(self, row, day, fee, price, role, side):
        qty = row["quantity"]
        prior = self.quantity()
        if prior and self.side != side:
            raise BacktestError("BD_NATIVE_OPPOSITE_POSITION")
        if not prior:
            self.start_equity = self.realized_cash
        self.realized_cash -= fee
        self.average = (prior * self.average + qty * price) / (qty + prior)
        self.lots.append(OpenLot(role, side, day, price, fee / qty, qty, row))

    def close(self, row, day, fee, price, role):
        remaining = row["quantity"]
        unit_fee = fee / remaining
        today = row["position_effect"] == "CLOSE_TODAY"
        for lot in tuple(self.lots):
            if lot.role != role or (lot.day == day) != today:
                continue
            qty = min(remaining, lot.quantity)
            gross = (price - lot.price) * lot.side * qty * self.multiplier
            fees = qty * (unit_fee + lot.unit_fee)
            self.realized_cash += gross - qty * unit_fee
            self.trades.append(
                {
                    **self._entry_fields(lot, qty),
                    "trade_id": f"{lot.entry['native_trade_id']}-{row['native_trade_id']}",
                    "status": "CLOSED",
                    "exit_at": row["modeled_fill_at"],
                    "exit_price": text(price),
                    "exit_signal_id": row["signal_id"],
                    "native_exit_id": row["native_trade_id"],
                    "fees": text(money(fees)),
                    "net_pnl": text(money(gross - fees)),
                    "unrealized_pnl": None,
                }
            )
            remaining -= qty
            lot.quantity -= qty
            if not lot.quantity:
                self.lots.remove(lot)
            if not remaining:
                break
        if remaining:
            raise BacktestError("BD_UNMATCHED_NATIVE_EXIT")
        if not self.lots:
            self.start_equity = None
            self.average = ZERO

    def _entry_fields(self, lot, qty):
        return {
            "contract": self.contract,
            "direction": "LONG" if lot.side > 0 else "SHORT",
            "sleeve": lot.role,
            "native_entry_id": lot.entry["native_trade_id"],
            "entry_signal_id": lot.entry["signal_id"],
            "entry_at": lot.entry["modeled_fill_at"],
            "entry_price": text(lot.price),
            "quantity": qty,
        }

    def marked(self, at: datetime, mark: Decimal):
        return [
            {
                **self._entry_fields(lot, lot.quantity),
                "trade_id": f"{lot.entry['native_trade_id']}-open",
                "status": "OPEN",
                "marked_at": at.isoformat(),
                "mark_price": text(mark),
                "exit_at": None,
                "exit_price": None,
                "fees": text(money(lot.unit_fee * lot.quantity)),
                "net_pnl": None,
                "unrealized_pnl": text(money(self.profit(lot, mark))),
            }
            for lot in self.lots
        ]

    def strategy_account(self, day, mark, rates, scale):
        from guiyi_quant.bd_strategy import BDAccount

        costs = ZERO
        core_net = ZERO
        for lot in self.lots:
            effect = "CLOSE_TODAY" if day == lot.day else "CLOSE"
            exit_fee = fee_per_lot(rates, effect, mark, self.multiplier, scale) * lot.quantity
            costs += exit_fee
            if lot.role == "core":
                core_net += self.profit(lot, mark) - lot.unit_fee * lot.quantity - exit_fee
        equity = self.equity(mark)
        return BDAccount(
            initial_capital=self.capital,
            equity=equity,
            core_qty=self.quantity("core"),
            tactical_qty=self.quantity("tactical"),
            side=self.side,
            core_net_profit=core_net,
            trade_net_profit=equity - self.start_equity - costs if self.start_equity is not None else ZERO,
            trade_start_equity=self.start_equity,
            long_margin_per_lot=mark * self.multiplier * rates["margin"],
            short_margin_per_lot=mark * self.multiplier * rates["short_margin"],
        )

    def reconcile(self, account, day, mark, margin_rate, settled=False):
        positions = [p for p in account.get_positions() if p.quantity]
        if len(positions) != int(bool(self.lots)):
            raise BacktestError("PLUS_NATIVE_POSITION_RECONCILIATION_FAILED")
        qty = self.quantity()
        mtm = margin = ZERO
        position = None
        if qty:
            (p,) = positions
            today = sum(lot.quantity for lot in self.lots if lot.day == day)
            if (
                p.order_book_id != self.contract
                or p.direction.name != ("LONG" if self.side > 0 else "SHORT")
                or p.quantity != qty
                or p.today_quantity != today
                or p.old_quantity != qty - today
            ):
                raise BacktestError("PLUS_NATIVE_POSITION_RECONCILIATION_FAILED")
            if settled:
                self.average = mark
            mtm = (mark - self.average) * self.multiplier * qty * self.side
            margin = mark * self.multiplier * qty * margin_rate
            position = {
                "last_price": raw_money(mark, p.last_price),
                "basis": raw_money(self.average, p.avg_price),
                "equity": raw_money(mtm, p.equity, account=True),
                "quantity": qty,
                "today_quantity": today,
            }
        equity = self.equity(mark)
        return {
            "native_cash": raw_money(equity - mtm - margin, account.cash, account=True),
            "native_equity": raw_money(equity, account.total_value, account=True),
            "native_margin": raw_money(margin, account.margin, account=True),
            "native_frozen_cash": raw_money(ZERO, account.frozen_cash),
            "native_position": position,
        }, money(equity)
