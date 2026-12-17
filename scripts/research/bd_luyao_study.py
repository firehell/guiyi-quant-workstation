"""Reproducible BD/Luyao ablations in the development Backtest Center. No independent matcher."""
import argparse
from collections import Counter, defaultdict
from datetime import datetime
from decimal import Decimal as D
import json
import os
from pathlib import Path
import time

from app.backtest_center.codec import digest
from app.backtest_center.bd_luyao_terms import RB_LIMIT, UR, UR_MARKET
from app.backtest_center.contracts import BacktestSelection
from app.backtest_center.native_strategy import FUSION, FUSION_PRODUCTS, FUSION_STUDIES
from app.backtest_center.provenance import code_digest
from app.backtest_center.rollover_identity import rollover_code_digest
from app.backtest_center.selection import SelectionBlocked, prepare_selection, selection_key
from app.backtest_center.settlement import settlement_day
from app.backtest_center.store import RunStore, verify_fusion_messages
from app.backtest_center.worker import Settings, Worker

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "services/quant-api/app/strategy_center/bd_luyao_results.json"
START, END = "2025-11-01", "2026-10-31"
ZERO = D(0)


def settings():
    from app.api.workstation_settings import PROFILE, profile
    from app.private_settings import load_private_readonly_settings, read_only_dependency_environment
    from app.runtime_handover import runtime_directory

    paths, _ = profile(runtime_directory() / PROFILE)
    os.environ.update({k: v for k, v in paths.items() if k.startswith("GUIYI_BACKTEST_")})
    values, _ = load_private_readonly_settings(Path.home() / "Library/Application Support/GuiyiQuant/project.env")
    os.environ.update(read_only_dependency_environment(values))
    os.environ["GUIYI_BACKTEST_STORE"] = str(ROOT / ".run/backtest-preview/runs.sqlite3")
    return Settings.local()


def variant(plan, identity, selection, profile_id, ticks):
    # Market and cost inputs are independent of the policy. Bind the new config to every
    # leg; the worker reloads selection, checks signatures and re-hashes the inputs at use.
    study = plan.with_fusion_study(profile_id, ticks)
    base = identity["rollover"]
    legs = [{**source, "config": leg.model_dump(mode="json")}
            for source, leg in zip(base["legs"], study.native_legs, strict=True)]
    roll = {**base, "legs": legs}
    key = digest([identity["preflight_id"], roll, study.config.model_dump(mode="json")])
    proof = {**identity, **selection_key(selection, key), "rollover": roll,
             "input_sha256": digest(roll), "segments": study.segments}
    return study.config, proof


def run(store, product, attempt, start=START, end=END, *, rolling=False, stages="ABCDEF"):
    selection = BacktestSelection(product=product, strategy_id=FUSION, signal_frequency="30m", start=start, end=end)
    blocked = None
    try:
        plan, identity = prepare_selection(selection)
    except SelectionBlocked as exc:
        blocked = dict(status="BLOCKED", reason=exc.code, contract=exc.contract,
                       trading_day=str(exc.trading_day) if exc.trading_day else None,
                       missing_rank1_days=len(exc.missing_rank1))
        print(product, blocked, flush=True)
    for profile_id, (stage, direction) in FUSION_STUDIES.items():
        if stage not in stages or (stages == "FGHI" and direction != "BOTH"):
            continue
        if rolling and (stage, direction) != ("F", "BOTH"):
            continue
        for ticks in ((1,) if rolling else (1, 2)):
            item = dict(product=product, stage=stage, direction=direction, slippage_ticks=ticks)
            if blocked:
                yield {**item, **blocked}
                continue
            config, proof = variant(plan, identity, selection, profile_id, ticks)
            row = store.submit_selection("bdly-" + digest([proof["preflight_id"], attempt]), config, proof)
            key = row["run_id"]
            deadline = time.monotonic() + 540
            while row["status"] in ("QUEUED", "RUNNING", "CANCELING"):
                if time.monotonic() >= deadline:
                    raise RuntimeError("BD_LUYAO_RUN_PENDING " + key)
                time.sleep(0.5)
                row = store.get(key)
            print(product, stage, direction, ticks, key, row["status"], row["diagnostic"], flush=True)
            if row["status"] != "SUCCEEDED":
                yield {**item, "status": "BLOCKED", "reason": row["diagnostic"] or row["status"], "run_id": key}
                continue
            if row["config"] != config.model_dump(mode="json") or row["snapshot"]["input_sha256"] != proof["input_sha256"]:
                raise ValueError("BD_LUYAO_RUN_BINDING_MISMATCH")
            yield {**item, "run_id": key, "status": "COMPLETE", "result_digest": row["result_digest"]}


def require(ok):
    if not ok:
        raise ValueError("BD_LUYAO_STUDY_EVIDENCE_MISMATCH")


def audit_dated_orders(snapshot, report, product):
    """Check exchange order type, coverage of both rollover legs and actual fills."""
    policy = RB_LIMIT if product == "rb" else UR_MARKET
    days = snapshot["evaluation_trading_days"]
    require(snapshot["native_account_trading_days"] == days and snapshot["execution_policy_version"] == policy)
    terms = snapshot["order_terms_by_contract"]
    segments = snapshot["contract_segments"]
    require(set(terms) == {seg["contract"] for seg in segments})
    scope = defaultdict(set)
    for idx, segment in enumerate(segments):
        end = segments[idx + 1]["start"] if idx + 1 < len(segments) else segment["end"]
        scope[segment["contract"]].update(d for d in days if segment["start"] <= d <= end)
    for contract, profile in terms.items():
        key = "limit_order_trading_days" if product == "rb" else "market_order_trading_days"
        require(profile["order_policy"] == policy and profile[key] == sorted(scope[contract]))
        if product == "ur":
            require(profile["historical_order_terms_sha256"] == UR[contract])
    orders = {}
    for a in report["attempts"]:
        for child in a["orders"]:
            if "native_order_id" not in child:
                require(child["status"] == "NATIVE_ORDER_REJECTED")
                continue
            key = (a["contract"], child["native_order_id"])
            require(key not in orders and child["quantity"] <= (500 if product == "rb" else 200))
            orders[key] = child
            if product == "rb":
                require(child["order_type"] == "LIMIT"
                        and D(child["order_limit_price"]) == D(child["native_frozen_price"]["repr"]))
            if a["contract"] == "UR2405" and child["position_effect"] == "OPEN":
                require(child["quantity"] >= 4)
    filled, opened = Counter(), Counter()
    for f in report["native_fills"]:
        contract, day = f["contract"], f["trading_day"]
        require(day in scope[contract])
        key = (contract, f["native_order_id"])
        child = orders[key]
        filled[key] += f["quantity"]
        if product == "rb":
            delta = D(f["price"]) - D(child["order_limit_price"])
            require(delta <= 0 if f["side"] == "BUY" else delta >= 0)
        if f["position_effect"] == "OPEN":
            opened[contract, day] += f["quantity"]
            if product == "rb":
                require(opened[contract, day] <= 32000)
            elif contract == "UR2405" or (contract == "UR2409" and day >= "2024-04-24"):
                require(opened[contract, day] <= 2000)
    require(all(filled[key] == order["filled"] <= order["quantity"] for key, order in orders.items()))


def audit(row, publication, start=START, end=END):
    r = publication
    config, snapshot, report = r["config"], r["snapshot"], r["report"]
    require(r["run_id"] == row["run_id"] and snapshot["code_sha256"] == code_digest(FUSION)
            and snapshot["rollover_code_sha256"] == rollover_code_digest()
            and config["strategy_id"] == FUSION and config["sample_type"] == "experiment"
            and config["profile_id"] in FUSION_STUDIES
            and FUSION_STUDIES[config["profile_id"]] == (row["stage"], row["direction"])
            and (config["start"], config["end"]) == (start, end)
            and config["product"] == row["product"] and config["slippage_ticks"] == row["slippage_ticks"]
            and r["result_digest"] == row["result_digest"]
            and (snapshot["fusion_stage"], snapshot["direction"]) == (row["stage"], row["direction"]))
    messages = verify_fusion_messages(report, snapshot["selection_sessions"])
    if config["product"] in ("rb", "ur"):
        audit_dated_orders(snapshot, report, config["product"])
    days = [v["trading_day"] for v in r["equity"]]
    require(days == snapshot["evaluation_trading_days"] == report["evaluation_trading_days"])
    for day in days:
        settlement_day(r, day)
    attempts = {a["signal_id"]: a for a in report["attempts"]}
    fills = report["native_fills"]
    require(len(attempts) == len(report["attempts"]))
    fees = sum((D(f["fee"]) for f in fills), ZERO)
    for f in fills:
        require(datetime.fromisoformat(f["signal_available_at"]) < datetime.fromisoformat(f["modeled_fill_at"])
                < datetime.fromisoformat(f["native_fill_at"]))
        require(f["contract"] == attempts[f["signal_id"]]["contract"])
        require(row["direction"] in ("BOTH", f["direction"]))
    cycles, sleeves, opened = defaultdict(D), defaultdict(D), set()
    entries = {}
    for trade in r["trades"]:
        cycle = trade.get("cycle_id", trade["entry_signal_id"])
        if trade["status"] == "OPEN":
            opened.add(cycle)
            pnl = D(trade["unrealized_pnl"]) - D(trade["fees"])
        else:
            pnl = D(trade["net_pnl"])
        cycles[cycle] += pnl
        sleeves[trade["sleeve"]] += pnl
        if trade["sleeve"] == "core":
            entry = attempts[cycle]
            key = (trade["contract"], trade["direction"], entry["signal_bar_end"])
            require(key not in entries or entries[key] == cycle)
            entries[key] = cycle
    net = D(r["equity"][-1]["equity"]) - D(config["initial_capital"])
    require(abs(sum(cycles.values(), ZERO) - net) < D(".01"))
    require(abs(sum((D(t["fees"]) for t in r["trades"]), ZERO) - fees) < D(".01"))
    closed = {k: v for k, v in cycles.items() if k not in opened}
    metrics = r["summary"]["metrics"]
    require(len(closed) == metrics["trade_count"]["value"])
    excess = [(-v - D(attempts[k]["risk_budget"]), k) for k, v in closed.items()
              if "risk_budget" in attempts[k] and -v > D(attempts[k]["risk_budget"])]
    largest = max([ZERO, *closed.values()])
    actions = Counter(a["action"] for a in attempts.values())
    guard = Counter(child["candidate_guard"] for a in attempts.values()
                    for child in a["orders"] if child.get("candidate_guard"))
    # A single completed minute may touch 1R and 2R. Count distinct cycles, not orders.
    be = {f["cycle_id"] for f in fills if f["role"] == "BREAKEVEN_STOP"
          and not f["positions_after"].get(f["contract"])}
    trims = {f["cycle_id"] for f in fills if f["role"] == "TWO_R_TRIM"
             and f["sleeve"] == "tactical" and f["position_effect"] in ("CLOSE", "CLOSE_TODAY")}
    targets = {a["cycle_id"] for a in attempts.values() if a.get("target_reached") and a.get("cycle_id")}
    def pct(key):
        value = metrics[key]["value"]
        return str(D(value) * 100) if value is not None else None
    row.update(net_pnl=str(net), return_pct=pct("net_return"), max_drawdown_pct=pct("max_drawdown"),
               win_rate_pct=pct("win_rate"), trade_count=len(closed), fees=str(fees), open_cycles=len(opened),
               core_net=str(sleeves["core"]) if row["stage"] != "B" else None,
               tactical_net=str(sleeves["tactical"]) if row["stage"] != "B" else None,
               profit_loss_ratio=metrics["profit_loss_ratio"]["value"],
               mean_trade_net=str(sum(closed.values()) / len(closed)) if closed else None,
               largest_win=str(largest), net_without_largest_win=str(net - largest),
               trading_days=len(days), native_fills=len(fills), max_order_messages=messages,
               rollovers=len(report["rollovers"]), risk_overruns=len(excess),
               max_excess=str(max(excess)[0]) if excess else "0", breakeven_exits=len(be),
               reached_two_r=len(targets), trim_two_r=len(trims), guard_counts=dict(guard),
               no_anchor=actions["NO_VALID_ANCHOR"], code_sha256=snapshot["code_sha256"])
    row["source_sha256"] = digest([snapshot["data_revision"], snapshot["data_files"],
                                   snapshot["contract_segments"], snapshot["selection_sessions"]])
    veto = {(a["contract"], a["direction"], a["signal_bar_end"]) for a in attempts.values()
            if a["action"] in ("NO_VALID_ANCHOR", "INVALID_STOP_DIRECTION")}
    return {k: closed[v] for k, v in entries.items() if v in closed}, veto


def export(store, items):
    expected = {(p, stage, side, ticks) for p in FUSION_PRODUCTS
                for stage, side in FUSION_STUDIES.values() if stage in "ABCDEF" for ticks in (1, 2)}
    require(len(items) == len(expected) and expected == {
        (i["product"], i["stage"], i["direction"], i["slippage_ticks"]) for i in items})
    sources, pairs = defaultdict(set), {}
    for item in items:
        if item["status"] == "BLOCKED":
            require(bool(item["reason"]))
            continue
        require(item["status"] == "COMPLETE")
        trades, veto = audit(item, store.research_publication(item["run_id"]))
        sources[item["product"]].add((item["source_sha256"], item["code_sha256"]))
        pairs[item["product"], item["stage"], item["direction"], item["slippage_ticks"]] = trades, veto
    require(all(len(v) == 1 for v in sources.values()))
    for item in items:
        if item["stage"] != "C" or item["status"] != "COMPLETE":
            continue
        p, t = item["product"], item["slippage_ticks"]
        if (p, "A", "BOTH", t) not in pairs:
            continue
        base, _ = pairs[p, "A", "BOTH", t]
        selected, veto = pairs[p, "C", "BOTH", t]
        excluded = [base[k] for k in veto & base.keys()]
        item.update(shared_entries=len(base.keys() & selected.keys()), rejected_wins=sum(v > 0 for v in excluded),
                    rejected_losses=sum(v < 0 for v in excluded), rejected_net=str(sum(excluded, ZERO)),
                    unmatched_base=len(base.keys() - selected.keys() - veto), new_entries=len(selected.keys() - base.keys()))
    output = dict(study="bd_luyao_v1", start=START, end=END, items=items)
    staged = ARCHIVE.with_suffix(".tmp")
    staged.write_text(json.dumps(output, sort_keys=True, ensure_ascii=False, indent=2) + "\n")
    staged.replace(ARCHIVE)


def quarters(store, attempt):
    from datetime import date, timedelta

    # Fixed policy, no fitting. The source protocol uses a 12-month reference and a
    # three-month test step. Prior exposure prevents an independent OOS claim.
    for i in range(10):
        start = date(2024 + i // 4, 1 + 3 * (i % 4), 1)
        end = date(2024 + (i + 1) // 4, 1 + 3 * ((i + 1) % 4), 1) - timedelta(days=1)
        for product in FUSION_PRODUCTS:
            a, b = start.isoformat(), end.isoformat()
            item, = run(store, product, attempt, a, b, rolling=True)
            if item["status"] == "COMPLETE":
                audit(item, store.research_publication(item["run_id"]), a, b)
            yield dict(item, reference_start=start.replace(year=start.year - 1).isoformat(), start=a, end=b)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--attempt", type=int, default=1)
    parser.add_argument("--export", action="store_true")
    parser.add_argument("--rolling", action="store_true")
    args = parser.parse_args()
    if args.rolling and args.export:
        parser.error("Rolling accounts are audited separately")
    config = settings()
    store = RunStore(config.path, config.submission, bundle=config.bundle_path())
    path = config.path.parent / f"bd-luyao-{args.attempt}.json"
    if args.rolling:
        path = path.with_name("rolling-" + path.name)
    if not args.export:
        worker = Worker(config, store)
        worker.start()
        try:
            items = []
            rows = quarters(store, args.attempt) if args.rolling else (
                record for product in FUSION_PRODUCTS for record in run(store, product, args.attempt))
            for record in rows:
                items.append(record)
                staged = path.with_suffix(".tmp")
                staged.write_text(json.dumps(items, ensure_ascii=False))
                staged.replace(path)
        finally:
            worker.close()
    else:
        export(store, json.loads(path.read_text()))


if __name__ == "__main__":
    main()
