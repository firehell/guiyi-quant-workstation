"""Inspect an evaluation day using only the verified Run publication."""
from decimal import Decimal, InvalidOperation

from .errors import BacktestError
from .plus_reconcile import ACCOUNT_BINARY_TOLERANCE
from .plus_costs import MINIMUM_SIZE_EXECUTION_POLICY
from .replay import fill_roles, physical_scope, scoped_chart


def _verify_rollover_settlement(report, settlement, fills, contracts, previous_day, equity_change, multiplier, *, signed=False, minimum_size=False):
    from .rollover_trial import settlement_attribution

    contract = settlement["contract"]
    marks, positions = settlement["marks"], settlement["positions"]
    by_contract = {mark["contract"]: mark for mark in marks}
    required = {contract, *(fill["contract"] for fill in fills)}
    for switch in report["rollovers"]:
        if switch["trading_day"] == settlement["trading_day"]:
            required.update((switch["old_contract"], switch["new_contract"]))
    if previous_day is None:
        previous_positions = {}
    else:
        previous, = [s for s in report["native_settlements"] if s["trading_day"] == previous_day]
        previous_positions = previous["positions"]
    if (not isinstance(previous_positions, dict) or len(by_contract) != len(marks)
            or not (required | previous_positions.keys()) <= by_contract.keys()
            or not by_contract.keys() <= set(contracts)
            or positions != {mark["contract"]: mark["quantity"] for mark in marks if mark["quantity"]}
            or any(
                type(mark["quantity"]) is not int or (
                    not signed and (mark["quantity"] < 0 if minimum_size else mark["quantity"] not in (0, 1))
                ) for mark in marks
            )
            or by_contract[contract]["settlement"] != settlement["settlement_price"]):
        raise ValueError
    checked_marks = [dict(mark) for mark in marks]
    attributed = settlement_attribution(checked_marks, fills, previous_positions, multiplier=multiplier)
    if checked_marks != marks or abs(equity_change - attributed) > ACCOUNT_BINARY_TOLERANCE:
        raise ValueError
    return [code for code in contracts if code in by_contract]


def settlement_day(publication: dict, day: str) -> dict:
    report = publication["report"]
    config, snapshot = publication["config"], publication["snapshot"]
    if (report.get("native_analysis_source") != "rqalpha-plus/sys_analyser"
            or config.get("contract_selection") != "physical" or snapshot.get("physical_contract") != config["contract"]):
        raise BacktestError("BACKTEST_NATIVE_SETTLEMENT_UNAVAILABLE")
    curve = publication["equity"]
    points = [i for i, point in enumerate(curve) if point.get("trading_day") == day]
    if not points:
        raise BacktestError("BACKTEST_EVALUATION_DAY_NOT_FOUND")
    try:
        index, = points
        point = curve[index]
        settlement, = [s for s in report["native_settlements"] if s["trading_day"] == day]
        contracts = physical_scope(config, snapshot)
        rollover = len(contracts) > 1
        contract = settlement["contract"] if rollover else config["contract"]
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
        if any(f["contract"] not in contracts for f in fills):
            raise ValueError
        fees = sum((Decimal(f["fee"]) for f in fills), Decimal(0))
        if not fees.is_finite() or "native_position" not in after:
            raise ValueError
        fill_contracts = {fill["native_trade_id"]: fill["contract"] for fill in fills}
        if len(fill_contracts) != len(fills):
            raise ValueError
        links = {}
        for trade in publication["trades"]:
            if trade["contract"] not in contracts:
                continue
            for native_id in fill_contracts.keys() & fill_roles(trade).keys():
                if fill_contracts[native_id] == trade["contract"]:
                    # Ambiguous pairing leaves the underlying native fill readable.
                    links[native_id] = None if native_id in links else trade
        leg_bars = {}
        day_contracts = _verify_rollover_settlement(
            report, settlement, fills, contracts, curve[index - 1]["trading_day"] if index else None, equity - previous,
            snapshot.get("contract_multiplier", 10), signed=config.get("strategy_id") == "luyao_mechanical",
            minimum_size=snapshot.get("order_size_policy") == MINIMUM_SIZE_EXECUTION_POLICY,
        ) if rollover else [contract]
        for code in day_contracts:
            bars, _ = scoped_chart(publication["bars"], [], code, config, snapshot)
            leg_bars[code] = [bar for bar in bars if bar.get("trading_day") == day]
    except (BacktestError, KeyError, TypeError, ValueError, InvalidOperation):
        raise BacktestError("BACKTEST_NATIVE_SETTLEMENT_UNVERIFIED") from None
    return {"run_id": publication["run_id"], "result_digest": publication["result_digest"],
            "contract": contract, "trading_day": day, "data_revision": snapshot["data_revision"],
            "equity": point["equity"], "previous_equity": str(previous), "change": str(equity - previous),
            "drawdown": point["drawdown"], "fees": str(fees), "settlement": settlement, "fills": fills, "trade_links": links,
            "bars": leg_bars[contract], **({"bars_by_contract": leg_bars} if rollover else {})}
