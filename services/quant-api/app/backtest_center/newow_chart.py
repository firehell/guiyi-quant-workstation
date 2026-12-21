"""Immutable Backtest Center publications for the workstation. No signal pairing."""

from datetime import datetime
from decimal import Decimal, InvalidOperation
import re
import sqlite3

from guiyi_quant.newow.ai_analysis import AnalysisCombo, AnalysisSummary, rank_combos

from .codec import digest
from .native_strategy import strategy_for
from .replay import fill_roles, physical_scope

READ_ERRORS = (OSError, sqlite3.Error, KeyError, TypeError, ValueError, InvalidOperation, IndexError)


def _instant(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError("BACKTEST_TIMESTAMP_INVALID")
    return at


def _amount(value):
    if not isinstance(value, str) or not Decimal(value).is_finite():
        raise ValueError("BACKTEST_AMOUNT_INVALID")
    return value


def _identity(publication, run, product, strategy, frequency):
    config, snapshot = publication["config"], publication["snapshot"]
    rule = strategy_for("newow_" + strategy)
    contracts = physical_scope(config, snapshot)
    if (publication["run_id"] != run["run_id"] or publication["result_digest"] != run["result_digest"]
            or not contracts or not snapshot["input_sha256"] or not snapshot["data_revision"]
            or config["product"] != product or config["signal_frequency"] != frequency
            or config["strategy_id"] != rule.strategy_id or config["profile_id"] != rule.profile_id
            or config["formula_version"] != rule.formula_version or snapshot["decision_policy"] != rule.decision_policy
            or not rule.selects(frequency)):
        raise ValueError("BACKTEST_CHART_IDENTITY_MISMATCH")
    return dict(run_id=run["run_id"], result_digest=run["result_digest"], source=run["source"],
                product=product, strategy=strategy, frequency=frequency, contracts=list(contracts),
                since=config["start"], through=config["end"], formula_version=config["formula_version"],
                profile_id=config["profile_id"], input_sha256=snapshot["input_sha256"],
                data_revision=snapshot["data_revision"], slippage_ticks=config["slippage_ticks"],
                commission_multiplier=config["commission_multiplier"], initial_capital=config["initial_capital"])


def _summary(publication, cutoff, day):
    last = publication["equity"][-1]
    if (last["trading_day"] > day or publication["config"]["end"] > day or _instant(last["at"]) > cutoff):
        return None
    metrics = publication["summary"]["metrics"]
    count = metrics["trade_count"]["value"]
    if type(count) is not int or count < 0:
        raise ValueError("BACKTEST_COUNT_INVALID")
    return dict(net_return=_amount(metrics["net_return"]["value"]),
                max_drawdown=_amount(metrics["max_drawdown"]["value"]),
                win_rate=_amount(metrics["win_rate"]["value"]) if count else None,
                trade_count=count, settled_at=last["at"])


def _trades(publication, cutoff, day, identity):
    """Mask later legs and marks. Preserve the native clock, even across night sessions."""
    report = publication["report"]
    if report["evaluation_initial_position"] != "FLAT":
        raise ValueError("BACKTEST_INITIAL_POSITION_UNPROVEN")
    fills = {}
    for fill in report["native_fills"]:
        key = (fill["contract"], fill["native_trade_id"])
        if key in fills or key[0] not in identity["contracts"]:
            raise ValueError("BACKTEST_FILL_ID_INVALID")
        fills[key] = fill

    def leg(trade, role):
        # Current native Newow strategies have one fill per leg. Never approximate partial fills.
        ids = [i for i, effect in fill_roles(trade).items() if effect == role]
        if len(ids) != 1:
            raise ValueError("BACKTEST_LEG_UNPROVEN")
        fill = fills.pop((trade["contract"], ids[0]))
        opening = role == "ENTRY"
        segment = "entry" if opening else "exit"
        at = _instant(fill["native_fill_at"])
        modeled = _instant(fill["modeled_fill_at"])
        if (trade["direction"] != "LONG" or fill["direction"] != "LONG"
                or fill["side"] != ("BUY" if opening else "SELL")
                or fill["position_effect"] not in (("OPEN",) if opening else ("CLOSE", "CLOSE_TODAY"))
                or fill["quantity"] != trade["quantity"] or fill["quantity"] <= 0
                or not identity["since"] <= fill["trading_day"] <= identity["through"]
                or modeled != _instant(trade[segment + "_at"]) or at < modeled
                or Decimal(_amount(fill["price"])) != Decimal(trade[segment + "_price"])
                or Decimal(fill["price"]) <= 0):
            raise ValueError("BACKTEST_FILL_CONFLICT")
        if at > cutoff or fill["trading_day"] > day:
            return None
        return dict(id=ids[0], at=fill["native_fill_at"], day=fill["trading_day"], price=fill["price"],
                    fee=_amount(fill["fee"]), role=fill.get("role"))

    rows = []
    for trade in publication["trades"]:
        entry = leg(trade, "ENTRY")
        if trade["status"] not in ("CLOSED", "OPEN"):
            raise ValueError("BACKTEST_TRADE_STATUS_UNKNOWN")
        exit_leg = leg(trade, "EXIT") if trade["status"] == "CLOSED" else None
        if not entry:
            if exit_leg:
                raise ValueError("BACKTEST_FILL_ORDER_INVALID")
            continue
        if exit_leg and _instant(exit_leg["at"]) < _instant(entry["at"]):
            raise ValueError("BACKTEST_FILL_ORDER_INVALID")
        row = dict(trade_id=trade["trade_id"], contract=trade["contract"], quantity=trade["quantity"],
                   entry=entry, exit=exit_leg, net_pnl=_amount(trade["net_pnl"]) if exit_leg else None,
                   fees=_amount(trade["fees"]) if exit_leg else entry["fee"])
        if trade["status"] == "OPEN" and trade.get("marked_at") and _instant(trade["marked_at"]) <= cutoff:
            row.update(marked_at=trade["marked_at"], unrealized_pnl=_amount(trade["unrealized_pnl"]))
        rows.append(row)
    if fills:
        raise ValueError("BACKTEST_UNLINKED_FILLS")
    rows.sort(key=lambda r: _instant(r["entry"]["at"]))
    if any(not prev["exit"] or _instant(prev["exit"]["at"]) > _instant(cur["entry"]["at"])
           for prev, cur in zip(rows, rows[1:])):
        raise ValueError("BACKTEST_POSITION_CONFLICT")
    return rows


def chart_account(publication, run, product, study, cutoff):
    result = _identity(publication, run, product, study["strategy"], study["frequency"])
    day, contract = study["through"], study["physical_contract"]
    rows = _trades(publication, cutoff, day, result)
    report = publication["report"]
    days = report["evaluation_trading_days"]
    segments = publication["snapshot"].get("contract_segments")
    status = "ready"
    if day not in days:
        status = "outside_window"
    elif contract not in result["contracts"] or segments and not any(
        s["contract"] == contract and s["start"] <= day <= s["end"] for s in segments
    ):
        status = "contract_mismatch"
    opened = rows[-1] if rows and not rows[-1]["exit"] else None
    if opened and status == "ready" and opened["contract"] != contract:
        status = "contract_mismatch"
    closed = [row for row in rows if row["exit"]]
    return dict(**result, status=status, closed=closed[::-1], opened=opened,
                summary=_summary(publication, cutoff, day))


def _execution_files(snapshot, report, contracts):
    """The common bundle revision deliberately excludes the contract minute file."""
    files = snapshot.get("data_files") or {}
    profiles = report.get("dated_cost_profiles")
    evidence = []
    for code in contracts:
        if profiles is not None:
            profile = profiles.get(code) or {}
            artifact = files.get(code + ".dated_cost_profile.json")
        else:
            if len(contracts) != 1:
                return None
            profile = report.get("dated_cost_profile") or {}
            artifact = files.get("dated_cost_profile.json")
        minute, rows = files.get(code + ".h5"), profile.get("cost_rows_sha256")
        if (not all(isinstance(v, str) and re.fullmatch(r"[a-f0-9]{64}", v) for v in (minute, artifact, rows))
                or artifact != profile.get("cost_artifact_sha256")):
            return None
        evidence.append((code, minute, artifact, rows))
    return evidence


def compare_runs(product, day, cutoff, latest, load, cancelled):
    """Only compare like-for-like completed accounts. Missing rows remain visible."""
    rows, eligible, cohorts = [], [], set()
    for strategy in ("oscillation", "trend"):
        for frequency in ("1w", "1d", "60m"):
            if cancelled():
                raise ValueError("NEWOW_CANCELLED")
            row = dict(strategy=strategy, frequency=frequency, reason="no_run", summary=None,
                       score=None, is_best=False)
            rows.append(row)
            try:
                run = latest(product, "newow_" + strategy, frequency)
                if not run:
                    continue
                pub = load(run)
                info = _identity(pub, run, product, strategy, frequency)
                metrics = _summary(pub, cutoff, day)
                row.update(**info, summary=metrics, reason="unsettled" if not metrics else None)
                if not metrics or metrics["trade_count"] < 3:
                    continue
                config, snap = pub["config"], pub["snapshot"]
                evidence = _execution_files(snap, pub["report"], info["contracts"])
                if not evidence:
                    cohorts.add(None)
                    continue
                cohort = digest([
                    evidence,
                    info["since"], info["through"], info["contracts"], snap.get("contract_segments"),
                    pub["report"]["evaluation_trading_days"], config["sample_type"], config["parameters"],
                    info["initial_capital"], info["slippage_ticks"], info["commission_multiplier"],
                    config["rollover_policy"], snap["execution_policy_version"], snap["money_policy"],
                    snap.get("cost_profile_id"), snap.get("cost_rows_sha256"), snap["data_revision"],
                    snap.get("execution_delay_minutes"), snap.get("rollover_policy"), snap.get("engine"),
                ])
                summary = AnalysisSummary(Decimal(metrics["net_return"]) * 100,
                                          float(Decimal(metrics["win_rate"]) * 100),
                                          Decimal(metrics["max_drawdown"]) * 100, metrics["trade_count"], 0, 0, 0)
                cohorts.add(cohort)
                eligible.append((row, AnalysisCombo(strategy, frequency, info["since"], info["through"],
                                                     0, info["input_sha256"], summary)))
            except READ_ERRORS:
                row.update(reason="unverified", summary=None)
    if len(cohorts) == 1 and None not in cohorts and len(eligible) >= 2:
        for (row, _), ranked in zip(eligible, rank_combos([combo for _, combo in eligible]), strict=True):
            row.update(score=str(ranked.score), is_best=ranked.is_best)
    return dict(schema_version="newow_backtest_comparison_v1", product=product, as_of=cutoff.isoformat(),
                executable=False, combos=rows, four_step_reason="NO_NATIVE_STRATEGY")
