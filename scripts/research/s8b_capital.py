"""Batch 8.3. Fixed lots and margin caps, always with the native shared Plus account."""
import argparse
from dataclasses import replace
from decimal import Decimal as D, localcontext
import gc
import gzip
import json
import os
from pathlib import Path
import sys
import sysconfig
import time
import traceback

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output/sprint8/capital"
LOTS = (4, 1, 2, 3)
CAPS = (100, 30, 20, 25, 35, 40)
CAPITAL = 200000
VERSION = "shared_htdy_a_v5_jm_fixed_open_v1"


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def start():
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory
    from app.research_center.htdy_portfolios import frozen_bundle
    from sprint_portfolio import BUNDLE

    values, _ = profile(runtime_directory() / PROFILE)
    exe = values["GUIYI_BACKTEST_PLUS_PYTHON"]
    prior = Path(values["GUIYI_BACKTEST_PLUS_BUNDLE"]).parent / ".guiyi-plus-step2-20261203-9j9bq2bb/bundle"
    env = {
        **os.environ, **{k: values[k] for k in PLUS},
        "GUIYI_BACKTEST_PLUS_BUNDLE": str(BUNDLE),
        "OPENBLAS_NUM_THREADS": "1",
        "HTDY_API_LIB": sysconfig.get_path("purelib"),
        "SPRINT_HT": str(frozen_bundle(ROOT / "output")),
        "SPRINT_JM": str(prior),
    }
    os.execve(exe, [exe, "-B", "-u", __file__, "--native", *sys.argv[1:]], env)


def size(plan, row, lots):
    """Only shrink an admitted four-lot P6 plan. Preserve its stop and adverse prices."""
    require(type(lots) is int and lots in LOTS, "JM_SIZE")
    if plan.status != "P6_RISK_ESTIMATED":
        return plan
    require(row.minimum_order == 1 and plan.target_lots == 4 and row.maximum_order >= 4,
            "JM_ORIGINAL_LOT_BOUNDS")
    require(plan.target_loss == plan.loss_per_lot * 4 and plan.required_margin > 0,
            "JM_ORIGINAL_PROTECTION")
    return replace(plan, target_lots=lots, target_loss=plan.loss_per_lot * lots,
                   required_margin=plan.required_margin * lots / 4)


def grid():
    return [(lots, cap, tick) for cap in CAPS for lots in LOTS for tick in (1, 2)]


def write(path, payload):
    require(path == path.resolve() and not path.exists(), "ARCHIVE_EXISTS")
    temp = path.with_name(path.name + f".tmp{os.getpid()}")
    with temp.open("xb") as f:
        f.write(payload)
    temp.replace(path)


def execute(p, lots, cap, tick, h, j, source):
    class FixedOpen(p.native.DecisionState):
        def estimate(self, basis):
            return size(super().estimate(basis), self.marks[basis.contract], lots)

    q, signals, minutes, events, parts, rank, legs, identity = j
    inputs = dict(jm=identity, ht={prod: p.ht.PINS[prod + ".60m"] for prod in h})
    label = f"jm{lots}-cap{cap}-{tick}"
    snap = dict(policy=VERSION, window=p.WINDOW, profile=label, jm_lots=lots, cap_pct=cap,
                capital=CAPITAL, slip=tick, max_margin=str(D(cap) / 100),
                max_positions=7, max_lots=100, risk_policy="none", delay=2,
                source=source, inputs=inputs, input_sha256=p.digest(inputs))
    uid = p.digest(snap)
    path = OUT / f"{label}-{uid}.json.gz"
    stream = OUT / (uid + ".minutes.gz")
    blocked = OUT / (uid + ".blocked.json")
    incomplete = OUT / (uid + ".incomplete.minutes.gz")
    require(all(x.resolve() == x for x in (path, stream, blocked, incomplete))
            and not (blocked.exists() and path.exists()), "ACCOUNT_PATH")
    if path.exists() or blocked.exists():
        if path.exists():
            with gzip.open(path) as f:
                r = json.load(f)
            require(r["sha"] == p.digest(r["result"]) and
                    p.ht.hashfile(stream) == r["result"]["minute_sha"], "ARCHIVE_DRIFT")
        else:
            r = json.loads(blocked.read_bytes())
            require(r.pop("sha") == p.digest(r) and p.ht.hashfile(incomplete) == r["minute_sha"]
                    and r["reason"] == "CASH_OR_MARGIN", "BLOCK_DRIFT")
        require(uid == p.digest(r["snapshot"]) == r["run_id"], "RUN_DRIFT")
        print("VERIFIED", label, uid)
        return
    books = {
        prod: p.book(CAPITAL, specs, segments, proof, snap, uid, p.ht.Sleeve,
                     inputs=sig, direction="both", params=())
        for prod, (sig, specs, segments, proof) in h.items()
    }
    b = books["jm"] = p.book(CAPITAL, legs, parts, rank, snap, uid, p.JMSleeve)
    policy = p.jmpolicy(q, signals, tick)
    policy.book = FixedOpen(uid, replace(policy.book.policy, initial_cash=D(CAPITAL)),
                            calendar=policy.book.calendar)
    b.policy, b.schedule, b.minutes, b.applications = policy, events, minutes, []
    print("START", label, uid, time.strftime("%T"))
    t = time.monotonic()
    tmp = stream.with_suffix(f".tmp{os.getpid()}")
    try:
        with gzip.open(tmp, "xt", compresslevel=1) as out:
            run = p.Portfolio(books, snap, out)
            result = p.ht.run_engine(run)
    except p.BacktestError as exc:
        if exc.code != "CASH_OR_MARGIN":
            raise
        failure = dict(snapshot=snap, run_id=uid, reason=exc.code,
                       at=run.last_min.isoformat(), min_cash=str(run.cash_min),
                       steps=run.steps, minute_sha=p.ht.hashfile(tmp),
                       account=run.failed_balance, latest=run.fills[-1] if run.fills else None)
        failure["sha"] = p.digest(failure)
        tmp.replace(incomplete)
        write(blocked, p.encode(failure).encode())
        print("BLOCKED", label, exc.code, failure["at"])
        return
    tmp.replace(stream)
    result["minute_sha"] = p.ht.hashfile(stream)
    result = json.loads(json.dumps(result, default=str, allow_nan=False))
    raw = p.encode(dict(run_id=uid, snapshot=snap, result=result, sha=p.digest(result)))
    write(path, gzip.compress(raw.encode(), compresslevel=2))
    print("DONE", label, len(run.fills), run.daily[-1]["after"]["equity"], round(time.monotonic()-t, 1))


def main():
    sys.path.append(os.environ["HTDY_API_LIB"])
    import sprint_portfolio_native as p

    ap = argparse.ArgumentParser()
    ap.add_argument("--lots", type=int, choices=LOTS, nargs="+", default=LOTS)
    ap.add_argument("--caps", type=int, choices=CAPS, nargs="+", default=CAPS)
    args = ap.parse_args(sys.argv[2:])
    require(OUT == OUT.resolve(), "OUT")
    OUT.mkdir(parents=True, exist_ok=True)
    with p.bundle_access(p.BUNDLE, exclusive=True), localcontext(p.ht.MONEY_CONTEXT):
        print("PREPARE", time.strftime("%T"))
        j = p.common_jm()
        h = {k: p.common_ht(k) for k in p.ht.PRODUCTS}
        source = {
            k: p.ht.hashfile(Path(m.__file__)) for k, m in list(sys.modules.items())
            if k.startswith(("scripts.research.subing_", "scripts.research.phase1_",
                             "guiyi_quant.subing_", "guiyi_quant.newow.trend_band",
                             "htdy_portfolio", "guiyi_quant.htdy_paper.execution",
                             "phase1_", "app.backtest_center.", "sprint_portfolio"))
            and getattr(m, "__file__", None)
        }
        source["s8b_capital"] = p.ht.hashfile(Path(__file__))
        for lots, cap, tick in grid():
            if lots in args.lots and cap in args.caps:
                with localcontext(p.ht.MONEY_CONTEXT):
                    execute(p, lots, cap, tick, h, j, source)
                gc.collect()


if __name__ == "__main__":
    try:
        if "--native" not in sys.argv:
            start()
        main()
    except Exception as exc:
        print("STOP", type(exc).__name__, getattr(exc, "code", ""),
              [(Path(f.filename).name, f.lineno) for f in traceback.extract_tb(exc.__traceback__)[-9:]])
        raise SystemExit(1)
