"""Isolated, direct P6 sizing for two A + JM shared-account windows."""
from contextlib import ExitStack
import csv
from dataclasses import replace
from decimal import Decimal as D, localcontext
import gc
import gzip
import json
import os
from pathlib import Path
import sys
import time
import traceback
from types import FunctionType, SimpleNamespace

import s8b_capital as old
from s8b_capital import CAPITAL, ROOT, require, write

OUT = ROOT / "output/sprint9/capital"
VERSION = "A_JM_V5_direct_minimum_multiple_v1"


def bind(fn, **overrides):
    """Private globals, leaving the source modules and other accounts untouched."""
    local = FunctionType(fn.__code__, {**fn.__globals__, **overrides},
                         fn.__name__, fn.__defaults__, fn.__closure__)
    local.__kwdefaults__ = fn.__kwdefaults__
    return local


def direct_estimate(lots):
    from guiyi_quant import subing_original_risk24 as p6

    require(type(lots) is int and lots in (1, 2, 3), "TARGET")
    review = bind(p6.rules.review_sizing, MINIMUM_MULTIPLE=lots)
    rules = SimpleNamespace(**{**vars(p6.rules), "review_sizing": review, "MINIMUM_MULTIPLE": lots})
    return bind(p6.Account.estimate, rules=rules, VERSION=f"{VERSION}_x{lots}")


def control(window, cap, tick):
    with (old.OUT if window == 561 else old.OUT.parent / "extension").joinpath(
            "summary.csv").open() as f:
        rows = (r for r in csv.DictReader(f) if int(r["tick"]) == tick)
        if window == 561:
            row, = [r for r in rows if int(r["lots"]) == 4 and int(r["cap"]) == cap]
            path = ROOT / row["artifact"]
        else:
            row, = [r for r in rows if r["group"] == ("risk" if cap == 30 else "both")]
            path = old.OUT.parent / "extension" / row["artifact"]
    return row, path


def inputs(p, days, h, j):
    if days == 561:
        return dict(jm=j[-1], ht={k: p.ht.PINS[k + ".60m"] for k in h})
    return dict(jm=j[-1], ht={
        k: dict(pin=p.ht.PINS[k + ".60m"], payload=p.digest(s), rank=p.digest(r),
                slices=[(cfg.contract, packet.slice_hash, cost.rows_sha256, cost.artifact_sha256)
                        for cfg, packet, cost in specs])
        for k, (s, specs, _, r) in h.items()
    })


def execute(p, days, lots, cap, tick, h, j, snap):
    estimate_target = direct_estimate(lots)

    class Direct(p.native.DecisionState):
        def estimate(self, basis):
            row = self.marks[basis.contract]
            require(row.minimum_order == 1, "JM_MINIMUM")
            plan = estimate_target(self, basis)
            require(plan.target_lots in (None, lots), "JM_TARGET")
            if plan.status == "P6_RISK_ESTIMATED":
                require(plan.target_lots == lots and row.maximum_order >= lots
                        and plan.target_loss == plan.loss_per_lot * lots
                        and plan.required_margin > 0, "JM_PROTECTION")
            return plan

    class Shared(p.Portfolio):
        expected_days = days

    uid = p.digest(snap)
    path = OUT / f"{snap['profile']}-{uid}.json.gz"
    stream = OUT / (uid + ".minutes.gz")
    if path.exists():
        with gzip.open(path) as f:
            r = json.load(f)
        require(r["sha"] == p.digest(r["result"]) and p.ht.hashfile(stream) == r["result"]["minute_sha"]
                and uid == p.digest(r["snapshot"]) == r["run_id"], "ARCHIVE_DRIFT")
        print("VERIFIED", snap["profile"], uid)
        return
    require(not stream.exists(), "ORPHAN_CLOCK")
    books = {k: p.book(CAPITAL, specs, segments, proof, snap, uid, p.ht.Sleeve,
                       inputs=sig, direction="both", params=())
             for k, (sig, specs, segments, proof) in h.items()}
    if days == 561:
        q, signals, minutes, events, parts, rank, legs, _ = j
        policy = p.jmpolicy(q, signals, tick)
    else:
        from scripts.research import subing_v5_transfer as v, subing_original_management84 as management
        legs, parts, rank, calendar, physical, events, minutes, _ = j
        policy = v.decisions(uid, "jm", tick, calendar, physical, events, p.quarter, management)
    b = books["jm"] = p.book(CAPITAL, legs, parts, rank, snap, uid, p.JMSleeve)
    policy.book = Direct(uid, replace(policy.book.policy, initial_cash=D(CAPITAL)),
                         calendar=policy.book.calendar)
    b.policy, b.schedule, b.minutes, b.applications = policy, events, minutes, []
    print("START", snap["profile"], uid, time.strftime("%T"))
    t = time.monotonic()
    tmp = stream.with_suffix(f".tmp{os.getpid()}")
    with gzip.open(tmp, "xt", compresslevel=1) as f:
        run = Shared(books, snap, f)
        result = p.ht.run_engine(run)
    tmp.replace(stream)
    result["minute_sha"] = p.ht.hashfile(stream)
    result = json.loads(json.dumps(result, default=str, allow_nan=False))
    raw = p.encode(dict(run_id=uid, snapshot=snap, result=result, sha=p.digest(result)))
    write(path, gzip.compress(raw.encode(), compresslevel=2))
    print("DONE", snap["profile"], len(run.fills), run.daily[-1]["after"]["equity"], round(time.monotonic()-t, 1))


def main(days):
    sys.path.append(os.environ["HTDY_API_LIB"])
    import sprint_portfolio_native as p
    from scripts.research import subing_original_management84, subing_v5_holding  # noqa: F401

    require(OUT == OUT.resolve(), "OUT")
    print("PREPARE", days, time.strftime("%T"))
    with ExitStack() as stack, localcontext(p.ht.MONEY_CONTEXT):
        if days == 165:
            import s8tail as tail
            import s8tail_ht
            evidence = tail.selection()
            require(p.encode(evidence).encode() == (tail.OUT / "selection.json").read_bytes(), "INPUT_DRIFT")
            stack.enter_context(p.bundle_access(tail.JM_SOURCE))
            stack.enter_context(p.bundle_access(tail.BUNDLE, exclusive=True))
            j = tail.jm_inputs(p, evidence)
            h = {k: s8tail_ht.prepare(k, tail.BUNDLE) for k in p.ht.PRODUCTS}
            window = [tail.START, tail.END]
        else:
            stack.enter_context(p.bundle_access(p.BUNDLE, exclusive=True))
            j = p.common_jm()
            h = {k: p.common_ht(k) for k in p.ht.PRODUCTS}
            window = p.WINDOW
        data = inputs(p, days, h, j)
        source = {name: p.ht.hashfile(Path(mod.__file__)) for name, mod in list(sys.modules.items())
                  if name.startswith(("scripts.research.subing_", "scripts.research.phase1_", "guiyi_quant.subing_",
                                      "guiyi_quant.newow.trend_band", "htdy_portfolio", "guiyi_quant.htdy_paper.execution",
                                      "phase1_", "app.backtest_center.", "sprint_portfolio", "s8tail", "s8b_capital"))
                  and getattr(mod, "__file__", None)}
        source["s9c_capital"] = p.ht.hashfile(Path(__file__))
        for cap in (30, 100):
            for tick in (1, 2):
                row, baseline = control(days, cap, tick)
                with gzip.open(baseline) as f:
                    raw = json.load(f)
                require(row["run_id"] == raw["run_id"] == p.digest(raw["snapshot"])
                        and p.digest(data) == raw["snapshot"]["input_sha256"]
                        and raw["sha"] == p.digest(raw["result"]), "BASELINE_DRIFT")
                del raw
                for lots in (1, 2, 3):
                    snap = dict(policy=VERSION, window=window, profile=f"d{days}-jm{lots}-cap{cap}-{tick}",
                                jm_lots=lots, cap_pct=cap, capital=CAPITAL, slip=tick, max_margin=str(D(cap)/100),
                                max_positions=7, max_lots=100, risk_policy="none", delay=2, source=source,
                                inputs=data, input_sha256=p.digest(data), control_run=row["run_id"])
                    with localcontext(p.ht.MONEY_CONTEXT):
                        execute(p, days, lots, cap, tick, h, j, snap)
                    gc.collect()


if __name__ == "__main__":
    try:
        days = int(sys.argv[-1])
        require(days in (165, 561), "WINDOW")
        if "--native" not in sys.argv:
            import sprint_portfolio
            if days == 165:
                import s8tail
                sprint_portfolio.BUNDLE = s8tail.BUNDLE
            bind(old.start, __file__=__file__)()
        main(days)
    except Exception as exc:
        print("STOP", type(exc).__name__, getattr(exc, "code", ""),
              [(Path(f.filename).name, f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-9:]])
        raise SystemExit(1)
