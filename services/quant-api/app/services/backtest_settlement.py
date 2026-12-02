"""Inspect an evaluation day using only the verified Run publication."""
from decimal import Decimal, InvalidOperation

from app.backtest_center.errors import BacktestError
from app.backtest_center.plus_reconcile import ACCOUNT_BINARY_TOLERANCE
from app.backtest_center.replay import fill_roles, scoped_chart


BACKTEST_READ_VERSION = "0.1.2"


def settlement_day(publication: dict, day: str) -> dict:
    report = publication["report"]
    config, snapshot = publication["config"], publication["snapshot"]
    contract = config["contract"]
    if (report.get("native_analysis_source") != "rqalpha-plus/sys_analyser"
            or config.get("contract_selection") != "physical"
            or snapshot.get("physical_contract") != contract):
        raise BacktestError("BACKTEST_NATIVE_SETTLEMENT_UNAVAILABLE")
    curve = publication["equity"]
    points = [i for i, point in enumerate(curve) if point.get("trading_day") == day]
    if not points:
        raise BacktestError("BACKTEST_EVALUATION_DAY_NOT_FOUND")
    try:
        index, = points
        point = curve[index]
        settlement, = [s for s in report["native_settlements"] if s["trading_day"] == day]
        after = settlement["after"]
        native_equity = Decimal(after["native_equity"]["repr"])
        equity = Decimal(point["equity"])
        previous = Decimal(curve[index - 1]["equity"] if index else report["evaluation_initial_equity"])
        if (not all(value.is_finite() for value in (native_equity, equity, previous))
                or abs(native_equity - equity) > ACCOUNT_BINARY_TOLERANCE or settlement["at"] != point["at"]):
            raise ValueError
        if not isinstance(report["native_fills"], list):
            raise ValueError
        fills = [f for f in report["native_fills"] if f["trading_day"] == day]
        if any(f["contract"] != contract for f in fills):
            raise ValueError
        fees = sum((Decimal(f["fee"]) for f in fills), Decimal(0))
        if not fees.is_finite() or "native_position" not in after:
            raise ValueError
        fill_ids = {fill["native_trade_id"] for fill in fills}
        if len(fill_ids) != len(fills):
            raise ValueError
        links = {}
        for trade in publication["trades"]:
            if trade["contract"] == contract:
                for native_id in fill_ids.intersection(fill_roles(trade)):
                    # Ambiguous pairing leaves the underlying native fill readable.
                    links[native_id] = None if native_id in links else trade
        bars, _ = scoped_chart(publication["bars"], [], contract, config, snapshot)
    except (KeyError, TypeError, ValueError, InvalidOperation):
        raise BacktestError("BACKTEST_NATIVE_SETTLEMENT_UNVERIFIED") from None
    return {"run_id": publication["run_id"], "result_digest": publication["result_digest"],
            "contract": contract, "trading_day": day, "data_revision": snapshot["data_revision"],
            "equity": point["equity"], "previous_equity": str(previous), "change": str(equity - previous),
            "drawdown": point["drawdown"], "fees": str(fees), "settlement": settlement, "fills": fills, "trade_links": links,
            "bars": [bar for bar in bars if bar.get("trading_day") == day]}
