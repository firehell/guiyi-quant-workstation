"""Inspect an evaluation day using only the verified Run publication."""
from datetime import date
from decimal import Decimal, InvalidOperation

from . import cffex_reporting
from .errors import BacktestError
from .plus_reconcile import ACCOUNT_BINARY_TOLERANCE, money
from .plus_costs import MINIMUM_SIZE_EXECUTION_POLICY
from .replay import fill_roles, physical_scope, scoped_chart


def _reporting_fees(settlement, fills, policy):
    if policy is None:
        if "order_reporting_policy" in settlement:
            raise ValueError
        return None
    if policy != cffex_reporting.POLICY or settlement["order_reporting_policy"] != policy:
        raise ValueError
    day = date.fromisoformat(settlement["trading_day"])
    by_contract = settlement["order_reporting_by_contract"]
    if {fill["contract"] for fill in fills} - by_contract.keys():
        raise ValueError
    reserve = settlement["legacy_reporting_cash_after_reserve_min"]
    if by_contract and day < cffex_reporting.TIERED_FROM:
        if reserve is None or not Decimal(reserve).is_finite() or Decimal(reserve) < 0:
            raise ValueError
    elif reserve is not None:
        raise ValueError
    amounts = {}
    for contract, events in by_contract.items():
        bar_fills = {fill["native_order_id"] for fill in fills if fill["contract"] == contract}
        submits, cancels, traded = (events[key] for key in
                                    ("submission_ids", "cancellation_ids", "filled_order_ids"))
        if (any(not isinstance(values, list) or any(not isinstance(value, str) or not value for value in values)
                or values != sorted(set(values)) for values in (submits, cancels, traded))
                or not submits or not (set(cancels) | set(traded)) <= set(submits)
                or set(traded) != bar_fills or events["orders_with_fills"] != len(traded)):
            raise ValueError
        fee = cffex_reporting.reporting_fee(day, len(submits) + len(cancels), len(traded))
        if fee != Decimal(events["fee"]):
            raise ValueError
        amounts[contract] = fee
    if sum(amounts.values(), Decimal(0)) != Decimal(settlement["order_reporting_fees"]):
        raise ValueError
    return amounts


def _verify_rollover_settlement(report, settlement, fills, contracts, previous_day, equity_change, multiplier, *, signed=False, minimum_size=False, reporting_fees=None):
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
    attributed = settlement_attribution(checked_marks, fills, previous_positions, multiplier=multiplier,
                                        reporting_fees=reporting_fees)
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
        reporting_fees = _reporting_fees(settlement, fills, snapshot.get("order_reporting_policy"))
        if reporting_fees is not None:
            fees += sum(reporting_fees.values(), Decimal(0))
            if money(fees) != Decimal(settlement["fees"]):
                raise ValueError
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
            snapshot.get("contract_multiplier", 10), signed=config.get("strategy_id") in ("luyao_mechanical", "bd_luyao"),
            minimum_size=snapshot.get("order_size_policy") == MINIMUM_SIZE_EXECUTION_POLICY,
            reporting_fees=reporting_fees,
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
