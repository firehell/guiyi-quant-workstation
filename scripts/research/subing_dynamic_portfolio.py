"""Stage 7. Isolated 20-product Plus account on the common forward bundle."""
import argparse
from collections import Counter, defaultdict
from dataclasses import replace
from datetime import date, datetime, timezone
from decimal import Context, Decimal as D, localcontext
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import sysconfig

if __name__ == "__main__" and "--native" in sys.argv:
    sys.path.append(os.environ["V5_API_LIB"])

from app.backtest_center.codec import digest
from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_reconcile import ACCOUNT_BINARY_TOLERANCE, MONEY_CONTEXT, money
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research import subing_course_audit as audit, subing_course_forward as loader
from scripts.research import subing_course_shared as shared, subing_dynamic_replay as replay
from scripts.research import subing_dynamic_audit as tranches
from scripts.research.subing_dynamic_management import BUDGET
from scripts.research.subing_atr_breadth import PRODUCTS
from scripts.research.subing_course_market import check
from scripts.research.subing_course_replay import seal
from scripts.research.subing_focus import PINS, focus

WINDOW = "forward"
ARMS = {"portfolio": "portfolio", "portfolio_staged": "focus"}
AT = datetime.fromisoformat


class RiskMinutes:
    """Compact duplicate decision rows into their already verified native minutes.

    Keep one original template per session. Validate every reconstructed decision
    against the supplied row before releasing the duplicate object graph.
    """

    def __init__(self, specs, minutes):
        self.packets = {c.contract: packet for c, packet, _ in specs}
        self.templates = {}
        for (key, at), original in minutes.items():
            session = self.packets[key].minutes[at].session
            self.templates.setdefault((key, session.start), original)
            check(self[key, at] == original, "PORTFOLIO_MINUTE_DRIFT")

    def __getitem__(self, item):
        key, stamp = item
        packet = self.packets[key]
        m = packet.minutes[stamp]
        at = m.end.astimezone(timezone.utc)
        base = self.templates[key, m.session.start]
        bar = replace(base.execution.bar, bar_end=at, confirmed_at=at,
                      open=m.open, high=m.high, low=m.low, close=m.close, volume=D(m.volume),
                      open_interest=D(m.open_interest) if m.open_interest is not None else None,
                      source_identity=packet.slice_hash + ":" + at.isoformat())
        return replace(base, execution=replace(base.execution, bar=bar), received_at=at)


def source_pins():
    modules = [Path(__file__), Path(shared.__file__), Path(audit.__file__), Path(tranches.__file__)]
    return dict(**replay.pins(), **{p.name: sha256(p.read_bytes()).hexdigest() for p in modules})


def prepare(product, bundle):
    inputs = loader.load(product, bundle)
    context = replay.context(WINDOW, product, inputs)
    frozen, events = replay.prepare(WINDOW, product, inputs, loader, "portfolio", ctx=context)
    staged, matched = replay.prepare(WINDOW, product, inputs, loader, "focus", ctx=context)
    check(matched == events and staged["files"] == frozen["files"]
          and staged["risk_minutes"] == frozen["risk_minutes"], "PORTFOLIO_PAIR")
    specs, segments, rank, minutes, physical = inputs
    check(len(rank) == loader.N and loader.START == frozen["start"] and loader.END == frozen["end"],
          "PORTFOLIO_PERIOD")
    for part in physical.values():
        # Pair lookups retain the complete 15m, 30m, 60m and daily tapes. The
        # raw 5m opening boxes and crossings are no longer needed after prepare.
        del part.item
    return ((specs, segments, rank, RiskMinutes(specs, minutes), physical),
            {"portfolio": frozen, "focus": staged}, events, context[-1])


def snapshot(sleeves, labels, pins, ticks, arm):
    p, *others = sorted(sleeves)
    days = [r["trading_day"] for r in sleeves[p].rank1]
    overlap = sorted(set(TRADING_PRODUCTS) & set(PRODUCTS))
    check(len(sleeves) == 20 and len(overlap) == 10 and len(days) == loader.N
          and set(labels) == set(sleeves) == set(PRODUCTS), "PORTFOLIO_UNIVERSE")
    for key in [p, *others]:
        check(list(labels[key]) == days == [r["trading_day"] for r in sleeves[key].rank1]
              and sleeves[key].policy.staged == (ARMS[arm] == "focus"), "PORTFOLIO_CALENDAR")
        for r in sleeves[key].rank1:
            label = labels[key][r["trading_day"]]
            if label["rank"] is not None:
                check(label["known_at"] and AT(label["known_at"]) < AT(r["first_session_open"]),
                      "PORTFOLIO_PRIORITY_CLOCK")
    ranks = {d: {p: labels[p][d]["rank"] for p in sleeves} for d in days}
    return dict(study=replay.STUDY, window=WINDOW, variant=arm, version=shared.VERSION, slip=ticks,
                entry_budget=str(BUDGET) if ARMS[arm] == "focus" else None,
                capital=1000000, delay=2, max_positions=5, max_margin="0.70", day_loss="0.05",
                start=days[0], end=days[-1], products=sorted(sleeves), paper_intersection=overlap,
                preopen=PINS[WINDOW], rank=ranks, protocol=replay.protocol(), modules=pins,
                sleeves={p: b.snapshot for p, b in sleeves.items()})


def _settled(snapshot, positions, equity, margin, floating):
    check(snapshot["positions"] == positions and D(snapshot["equity"]) == money(equity)
          and D(snapshot["margin"]) == margin, "PORTFOLIO_INVENTORY")
    targets = dict(total_value=equity, margin=margin, frozen_cash=D(0), cash=equity-margin-floating)
    native = snapshot["native"]
    check(native.keys() == targets.keys() and all(
        abs(D(native[k]) - target) <= ACCOUNT_BINARY_TOLERANCE for k, target in targets.items()),
        "PORTFOLIO_NATIVE_BALANCE")


def _inventory(result, books, snap):
    """Replay signed cash flows, marks and margins independently of the native witness."""
    contracts = {leg.contract: leg for b in books.values() for leg in b.legs}
    children = [o["native_order_id"] for a in result["attempts"] for o in a["orders"]
                if "native_order_id" in o]
    check(len(children) == len(set(children)) and all(
        x["contract"] in contracts for group in ("attempts", "trades", "fills") for x in result[group]),
        "PORTFOLIO_FOREIGN_ORDER")
    grouped, live = defaultdict(list), {}
    previous, peak_count, last = D(snap["capital"]), 0, None
    for f in result["fills"]:
        key, stamp = f["contract"], AT(f["native_fill_at"])
        check(last is None or stamp >= last, "PORTFOLIO_FILL_ORDER")
        last = stamp
        live[key] = live.get(key, 0) + (f["quantity"] if f["side"] == "BUY" else -f["quantity"])
        if not live[key]:
            del live[key]
        peak_count = max(peak_count, len(live))
        grouped[f["trading_day"], key].append(f)
    check(peak_count == result["peak_positions"] <= snap["max_positions"] and D(result["min_cash"]) >= 0
          and 0 <= D(result["peak_margin_pct"]) <= 100, "PORTFOLIO_LIMITS")
    held, peak_margin = {}, D(0)
    for row in result["daily"]:
        day = date.fromisoformat(row["day"])
        check(set(row["marks"]) == set(row["changes"]) == set(books), "PORTFOLIO_PRODUCT_DAY")
        after, before = {}, set(held)
        equity, pre = previous, previous
        margin = pre_margin = floating = D(0)
        for p, b in books.items():
            legs = [leg for leg in b.legs if day in leg.execution_days]
            marks = row["marks"][p]
            check([m["contract"] for m in marks] == [leg.contract for leg in legs], "PORTFOLIO_MARKS")
            change = D(0)
            for leg, mark in zip(legs, marks, strict=True):
                key = leg.contract
                facts = leg.packet.days[day]
                basis = facts.previous_settlement
                prior = quantity = held.get(key, 0)
                before.discard(key)
                flow, fees = -quantity * basis, D(0)
                for fill in grouped.pop((row["day"], key), ()):
                    price = D(fill["price"])
                    signed = fill["quantity"] if fill["side"] == "BUY" else -fill["quantity"]
                    if fill["position_effect"] == "OPEN":
                        basis = (basis * abs(quantity) + price * abs(signed)) / (abs(quantity) + abs(signed))
                    quantity += signed
                    flow -= signed * price
                    fees += D(fill["fee"])
                multiplier = GUIDED_PRODUCTS[p].multiplier
                gross = (flow + facts.settlement * quantity) * multiplier
                net = money(gross - fees)
                check((mark["previous_quantity"], mark["quantity"]) == (prior, quantity)
                      and D(mark["previous_settlement"]) == facts.previous_settlement
                      and D(mark["settlement"]) == facts.settlement and D(mark["gross"]) == money(gross)
                      and D(mark["fees"]) == money(fees) and D(mark["net"]) == net, "PORTFOLIO_MARK")
                change += net
                pre += net
                if quantity:
                    check(b.days[day] is leg, "PORTFOLIO_OLD_LEG")
                    after[key] = quantity
                    field = "long_margin_ratio" if quantity > 0 else "short_margin_ratio"
                    units = abs(quantity) * multiplier
                    margin += money(D(leg.costs.margin_at_settlement[day][field]) * units * facts.settlement)
                    pre_margin += money(D(leg.costs.rows[day][field]) * units * facts.pre_settlement_close)
                    floating += (facts.pre_settlement_close - basis) * quantity * multiplier
                    pre += (facts.pre_settlement_close - facts.settlement) * quantity * multiplier
            check(change == D(row["changes"][p]), "PORTFOLIO_DAILY_PRODUCT")
            equity += change
        check(not before and equity >= margin and equity - margin >= D(result["min_cash"]),
              "PORTFOLIO_SETTLEMENT_CASH")
        _settled(row["pre"], after, pre, pre_margin, floating)
        _settled(row["after"], after, equity, margin, D(0))
        peak_margin = max(peak_margin, margin / equity)
        held, previous = after, equity
    check(not grouped and held == live and D(result["peak_margin_pct"]) >= 100 * peak_margin,
          "PORTFOLIO_MARK_COVERAGE")


def verify(result, books, snap):
    """Use native order receipts, physical marks and shared settlements for the readback."""
    ticks = snap["slip"]
    capital = D(snap["capital"])
    daily = result["daily"]
    dates = [x["day"] for x in daily]
    check(dates == list(snap["rank"]) and len(dates) == loader.N, "PORTFOLIO_DAYS")
    _inventory(result, books, snap)
    previous = peak = capital
    dd, changes = D(0), []
    for row in daily:
        equity = D(row["after"]["equity"])
        delta = equity - previous
        check(set(row["changes"]) == set(books) and sum(map(D, row["changes"].values())) == delta
              and equity >= D(row["after"]["margin"]) and len(row["after"]["positions"]) <= 5,
              "PORTFOLIO_DAILY")
        changes.append(delta)
        peak, previous = max(peak, equity), equity
        dd = max(dd, 1 - equity / peak)
    rounds, by_product = [], {}
    starts = {day: D(daily[i-1]["after"]["equity"]) if i else capital for i, day in enumerate(dates)}
    ids, fills = set(), result["fills"]
    check(len({f["native_trade_id"] for f in fills}) == len(fills), "PORTFOLIO_TRADE_IDS")
    for p, b in books.items():
        specs = {leg.contract: (leg.config, leg.packet, leg.costs) for leg in b.legs}
        owners = {r["trading_day"]: r["contract"] for r in b.rank1}
        subset = [f for f in fills if f["contract"] in specs]
        report = dict(applications=result["applications"][p], native_fills=subset,
                      management=result["management"][p],
                      attempts=[a for a in result["attempts"] if a["contract"] in specs],
                      rollovers=result["rolls"][p])
        check([{k: v for k, v in a.items() if k != "status"} for a in report["applications"]]
              == list(b.schedule.values()), "PORTFOLIO_DECISIONS")
        for attempt in report["attempts"]:
            if attempt["role"] != "OPEN":
                continue
            check(snap["entry_budget"] or not attempt.get("add_to"), "PORTFOLIO_UNEXPECTED_ADD")
            for child in attempt["orders"]:
                day = attempt["trading_day"]
                check(attempt["priority_day"] == day and attempt["priority"] == snap["rank"][day][p],
                      "PORTFOLIO_DISPATCH_RANK")
                if snap["entry_budget"] and child["filled"]:
                    check(D(attempt["budget_start"]) == starts[day]
                          and D(attempt["risk_budget"]) == starts[day] * BUDGET, "PORTFOLIO_TRADE_BUDGET")
        entries, groups, allocation, by_day = tranches._fills(report, specs, owners, ticks)
        audit._rolls(report, b.rank1, entries, by_day)
        trades = [t for t in result["trades"] if t["contract"] in specs]
        terminal = [t for t in trades if t["status"] == "OPEN"]
        check(len(terminal) <= (2 if snap["entry_budget"] else 1), "PORTFOLIO_TERMINAL")
        report["terminal_position"] = terminal[0] if terminal else None
        report["terminal_positions"] = terminal
        read = dict(report=report, trades=trades, equity=[dict(at=daily[-1]["at"], trading_day=dates[-1])])
        rows, _ = tranches._rounds(read, entries, groups, allocation, specs, GUIDED_PRODUCTS[p].multiplier)
        by_product[p] = audit._stats(rows)
        check(D(by_product[p]["net"]) == sum(D(d["changes"][p]) for d in daily), "PORTFOLIO_ATTRIBUTION")
        ids.update(f["native_trade_id"] for f in subset)
        rounds.extend(dict(row, product=p) for row in rows)
    stats = audit._stats(rounds)
    check(len(ids) == len(fills) and D(stats["net"]) == previous - capital, "PORTFOLIO_TOTAL")
    count = len(changes)
    cuts = [0, (count + 2) // 3, (2 * count + 2) // 3, count]
    attempts = result["attempts"]
    return dict(**stats, days=len(dates), fees=str(money(sum((D(f["fee"]) for f in fills), D(0)))),
                ticks=ticks, fills=len(fills), drawdown_pct=str(dd * 100),
                additions=sum(r["additions"] for r in rounds), native_openings=sum(len(r["entry_ids"]) for r in rounds),
                thirds=[str(sum(changes[a:b])) for a, b in zip(cuts, cuts[1:])],
                min_cash=result["min_cash"], peak_margin_pct=result["peak_margin_pct"],
                peak_positions=result["peak_positions"], stops=result["stops"], by_product=by_product,
                rejections=dict(Counter(a["reason"] for a in attempts if a.get("reason"))),
                guards=dict(Counter(o["candidate_guard"] for a in attempts for o in a["orders"]
                                    if o.get("candidate_guard"))), rounds=rounds)


def execute(prepared, labels, pins, ticks, arm, folder):
    variant = ARMS[arm]
    books = {p: replay.build(p, WINDOW, inputs, frozen[variant], events, variant, ticks,
                             run_type=shared.SharedSleeve, points=points)
             for p, (inputs, frozen, events, points) in prepared.items()}
    snap = snapshot(books, labels, pins, ticks, arm)
    uid = digest(snap)
    path = folder / (uid + ".json")
    print("SHARED", arm, ticks, uid, flush=True)
    check(path.resolve() == path, "PORTFOLIO_PATH")
    if not path.exists():
        result = shared.run_shared(books, snap)
        check(source_pins() == pins and replay.protocol() == snap["protocol"], "PORTFOLIO_SOURCE_DRIFT")
        seal(path, dict(run_id=uid, snapshot=snap, result=result, result_sha256=digest(result)))
    record = json.loads(path.read_bytes())
    check(digest(record["snapshot"]) == record["run_id"] == uid and digest(record["result"]) == record["result_sha256"],
          "PORTFOLIO_IDENTITY")
    with localcontext(MONEY_CONTEXT):
        stats = verify(record["result"], books, snap)
    proof = dict(run_id=uid, result_sha256=record["result_sha256"], **stats)
    seal(folder / (uid + ".audit"), proof)
    print("VERIFIED", arm, ticks, stats["closed"], stats["wins"], stats["net"], stats["peak_positions"],
          stats["drawdown_pct"], flush=True)
    return dict(run_id=uid, ticks=ticks, result_sha256=proof["result_sha256"], audit_sha256=digest(proof))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true")
    args = parser.parse_args()
    if not args.native:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        settings, _ = profile(runtime_directory() / PROFILE)
        exe = settings["GUIYI_BACKTEST_PLUS_PYTHON"]
        os.execve(exe, [exe, "-B", "-u", __file__, "--native"],
                  {**os.environ, **{k: settings[k] for k in PLUS}, "V5_API_LIB": sysconfig.get_path("purelib")})
    import hdf5plugin  # noqa: F401
    current = Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"])
    bundles = {loader.bundle_for(p, current) for p in PRODUCTS}
    check(len(bundles) == 1, "PORTFOLIO_BUNDLE")
    bundle, = bundles
    with bundle_access(bundle):
        pins = source_pins()
        labels = focus(WINDOW)
        prepared = {}
        for p in PRODUCTS:
            with localcontext(Context(prec=28)):
                prepared[p] = prepare(p, bundle)
            gc.collect()
            print("INPUT", p, len(prepared), flush=True)
        check(source_pins() == pins, "PORTFOLIO_INPUT_DRIFT")
        for arm in ARMS:
            folder = replay.OUTPUT / arm
            check(folder.resolve() == folder, "PORTFOLIO_OUTPUT")
            folder.mkdir(parents=True, exist_ok=True)
            runs = []
            for ticks in (1, 2):
                with localcontext(Context(prec=28)):
                    runs.append(execute(prepared, labels, pins, ticks, arm, folder))
                gc.collect()
            group = dict(window=WINDOW, runs=runs, version=shared.VERSION, modules=pins, protocol=replay.protocol())
            seal(folder / ("verified-" + digest(group) + ".json"), group)


if __name__ == "__main__":
    main()
