"""Fixed annual LXJ runs with unmodified Backtest Center 1m matching and settlement."""

import argparse
from collections import Counter
from dataclasses import replace
from decimal import Decimal as D, localcontext
from pathlib import Path
import gzip
import json
import os
import sys
import sysconfig


def launch():
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory

    settings, _ = profile(runtime_directory() / PROFILE)
    exe = settings["GUIYI_BACKTEST_PLUS_PYTHON"]
    env = dict(os.environ, **{k: settings[k] for k in PLUS})
    env.update(HTDY_API_LIB=sysconfig.get_path("purelib"), OPENBLAS_NUM_THREADS="1")
    os.execve(exe, [exe, "-B", "-u", __file__, "--native", *sys.argv[1:]], env)


if __name__ == "__main__" and "--native" not in sys.argv:
    launch()


from lxj_native import (
    DAY,
    BOUNDED,
    MONEY_POLICY,
    BacktestError,
    run_engine,
    rollover_code_digest,
    bundle,
    bundle_access,
    NativeConfig,
    preflight,
    terms,
    execution_calendar,
    _require,
    digest,
    encode,
)
from lxj_managed_native import ManagedRun, order_bounds
from lxj_five_native import FiveRun, minute_inputs, inputs as five_inputs
from lxj_period_native import PeriodRun, inputs, pin
from lxj_period import warmup
from lxj_annual_calendar import HOME, SCOPE, load
import traceback


def write_once(path, body):
    path.parent.mkdir(exist_ok=True, parents=True)
    raw = encode(body).encode()
    if path.exists():
        _require(gzip.decompress(path.read_bytes()) == raw, "REPLAY_DRIFT")
        return
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(gzip.compress(raw, compresslevel=2, mtime=0))
    tmp.replace(path)


def prepare(p, year, freq):
    s = load(p, year)
    dest = HOME / str(year)
    calendar = json.loads((dest / "calendar" / f"{p}.json").read_bytes())
    _require(
        calendar["sha256"] == digest(calendar["payload"])
        and calendar["payload"]["input_sha256"] == digest(s),
        "CALENDAR",
    )
    all_sessions = calendar["payload"]["sessions"] | s["sessions"]
    extended = []
    data = []
    specs = []
    stats = Counter()
    plans = []
    errors = {}
    pins = []
    owners = {r["trading_day"]: r["contract"] for r in s["rank1"]}
    seen = set()
    for part in s["segments"]:
        c = NativeConfig(
            part["contract"],
            DAY(part["warmup"]),
            DAY(part["start"]),
            DAY(part["through"]),
            D(1000000),
            D(1),
            1,
            "historical",
            signal_frequency="1m",
            strategy_id="lxj_original",
            minimum_order_size=True,
        )
        sessions = {
            d: w
            for d, w in s["sessions"].items()
            if part["warmup"] <= d <= part["through"]
        }
        packet = preflight(c, bundle, sessions=sessions)
        pins.append([c.contract, packet.slice_hash])
        try:
            t, b = terms(c, packet)
            bounds = order_bounds(t, b)
            specs.append((c, packet, t))
        except BacktestError as exc:
            if exc.code != "PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED":
                raise
            bounds = {}
            errors[c.contract] = exc.code
        since = warmup(all_sessions, part["start"], int(freq[:-1]))
        history = packet
        if since < part["warmup"]:
            windows = {
                d: w for d, w in all_sessions.items() if since <= d <= part["through"]
            }
            history = preflight(
                replace(c, warmup_start=DAY(since)), bundle, sessions=windows
            )
            _require(
                all(history.minutes[at] == m for at, m in packet.minutes.items())
                and all(history.days[d] == v for d, v in packet.days.items()),
                "HISTORY_DRIFT",
            )
        with localcontext() as ctx:
            ctx.prec = 28
            args = (c, history, bounds, DAY(part["end"]))
            if freq == "1m":
                item = minute_inputs(*args)
            elif freq == "5m":
                item = five_inputs(*args)
            else:
                item = inputs(*args, freq)
        extended.append([c.contract, since, history.slice_hash, item[0][2]])
        stats.update(item[0][4])
        data.append(item)
        for at, (_, signals, _, _) in item[0][3].items():
            day = str(packet.minutes[at].session.day)
            _require(owners[day] == c.contract, "OWNER_DRIFT")
            seen.add(day)
            for k, r in signals.items():
                plans.append(
                    [
                        k,
                        c.contract,
                        day,
                        at.isoformat(),
                        r.side,
                        r.branch,
                        str(r.reference),
                        str(r.stop),
                        str(r.target),
                    ]
                )

    counts = Counter(v[0] for v in pins)
    repeats = {key: n for key, n in counts.items() if n > 1}
    expected = {"SI2506": 2, "SI2507": 2} if (p, year) == ("si", 2025) else {}
    _require(
        sorted(seen) == sorted(owners) and repeats == expected,
        "NATIVE_DRIFT",
    )
    src = dict(
        input_sha256=digest(s),
        product=p,
        frequency=freq,
        calendar=calendar["sha256"],
        extended=extended,
        period=pin("lxj_period"),
        model=pin("lxj_model"),
        five=pin("lxj_five"),
        days=sorted(seen),
        native=pins,
        errors=errors,
        stats=dict(stats),
        plans=plans,
        bar_count=sum(len(x[1]) for x in data),
        prefix_bars=sum(x[3] for x in data),
    )
    write_once(dest / freq / "signals" / f"{p}.gz", dict(data=src, sha=digest(src)))
    return s, specs, data, src


def contract_costs(specs):
    """One route per contract, one execution calendar per distinct primary segment."""
    from app.backtest_center.plus_costs import DatedCosts

    costs = {c.contract: t for c, _, t in specs}
    for key in costs:
        pieces = [(c, m, t) for c, m, t in specs if c.contract == key]
        if len(pieces) == 1:
            continue
        days = [d for c, m, _ in pieces for d in execution_calendar(c, m)]
        _require(days == sorted(set(days)), "OWNERSHIP_OVERLAP")
        sessions = sorted(
            {w for _, m, _ in pieces for w in m.sessions}, key=lambda w: w.start
        )
        combined = DatedCosts.load(
            bundle.parent / "historical-terms-2023-2026-v2" / "index.json",
            key,
            days,
            signal_frequency="1m",
            minimum_order_size=True,
            verified_sessions=tuple(sessions),
        )
        for c, m, t in pieces:
            for d in execution_calendar(c, m):
                _require(
                    t.rows[d] == combined.rows[d]
                    and t.margin_at_settlement[d] == combined.margin_at_settlement[d]
                    and t.minimum_market_bounds[d] == combined.minimum_market_bounds[d],
                    "REPEATED_DATED_TERMS_MISMATCH",
                )
        costs[key] = combined
    return costs


def study(p, year, freq, args):
    s, specs, data, src = prepare(p, year, freq)
    print(p, year, freq, "SOURCE", len(src["plans"]), len(src["errors"]))
    if src["errors"] or args.check:
        return
    if freq == "1m":
        data = [v[0] for v in data]
    runner = {"1m": ManagedRun, "5m": FiveRun}.get(freq, PeriodRun)
    dest = HOME / str(year) / freq / "accounts"
    base = dict(
        product=p,
        start=s["since"],
        end=s["through"],
        input_sha256=digest(s),
        physical_contracts=[c.contract for c, _, _ in specs],
        money_policy=MONEY_POLICY,
        frequency=freq,
        source=digest(src),
        original=pin("lxj_native"),
        model=pin("lxj_model"),
        policy=pin("lxj_management"),
        availability_policy="completed_plus_2_seconds",
        runner=pin("lxj_annual_native"),
        five=pin("lxj_five"),
        period=pin("lxj_period"),
        five_runner=pin("lxj_five_native"),
        period_runner=pin("lxj_period_native"),
        parent=pin("lxj_managed_native"),
        rollover=rollover_code_digest(),
        engine=specs[0][1].compatibility,
        native=[
            (c.contract, m.slice_hash, t.rows_sha256, t.artifact_sha256)
            for c, m, t in specs
        ],
        counts=src["stats"],
        capacity_proof="15m_count" if p in BOUNDED else "1m",
    )
    costs = contract_costs(specs)
    if len(costs) < len(specs):
        base.update(
            segment_keys=[(x["contract"], x["start"], x["end"]) for x in s["segments"]],
            merged_terms={k: t.rows_sha256 for k, t in costs.items()},
        )
    for mode in ["managed", "control"]:
        for tick in args.ticks:
            for k in args.models:
                with localcontext() as ctx:
                    ctx.prec = 28
                    triples = [
                        (
                            replace(
                                c,
                                signal_frequency=freq,
                                slippage_ticks=tick,
                                strategy_id=f"lxj_{freq}_{mode}_{k}",
                            ),
                            m,
                            t,
                        )
                        for c, m, t in specs
                    ]
                    cfg = replace(triples[0][0], end=DAY(s["through"]))
                    snap = dict(
                        base,
                        decision_policy=f"lxj_{freq}_size10_{mode}_v1",
                        mode=mode,
                        formula=k,
                        slippage=tick,
                        capital=str(cfg.initial_capital),
                    )
                    uid = digest(snap)
                    path = dest / f"{p}-{k}-{tick}-{mode}-{uid}.gz"
                    if path.exists():
                        continue
                    run = runner(
                        cfg,
                        uid,
                        triples,
                        costs,
                        s["segments"],
                        s["rank1"],
                        snap,
                        lambda _: None,
                        params=(k, mode),
                        direction="both",
                        inputs=data,
                    )
                    try:
                        res = run_engine(run)
                    except BacktestError as e:
                        if not run.started or e.code not in (
                            "SESSION_CLOSE_UNFILLED",
                            "CANNOT_CERTIFY_DAILY_OPEN_COUNT",
                        ):
                            raise
                        res = dict(
                            error=e.code,
                            fills=run.fills,
                            settlements=run.settlements,
                            attempts=[a for leg in run.legs for a in leg.attempts],
                        )
                    write_once(
                        path,
                        dict(run_id=uid, snapshot=snap, result=res, sha=digest(res)),
                    )
                    print(
                        p,
                        year,
                        freq,
                        k,
                        mode,
                        tick,
                        res.get("error", "OK"),
                        len(run.fills),
                        len(run.settlements),
                    )


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--native", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument(
        "--count-proof",
        action="store_true",
        help="Use the existing 15m daily count certificate and check actual submissions on every opening.",
    )
    ap.add_argument("--ticks", type=int, nargs="+", choices=(1, 2), default=[1, 2])
    ap.add_argument(
        "--models",
        type=int,
        nargs="+",
        choices=range(1, 10),
        default=list(range(1, 10)),
    )
    ap.add_argument(
        "--years", type=int, nargs="+", choices=(2024, 2025), default=[2024, 2025]
    )
    periods = ["5m", "1m", "15m", "30m", "60m"]
    ap.add_argument("--frequencies", nargs="+", choices=periods, default=periods)
    ap.add_argument("products", nargs="+", choices=SCOPE)
    args = ap.parse_args()
    _require(
        len(SCOPE) == 41
        and rollover_code_digest()
        == "9a892ca9bead7d04df1309f5689815b92567c6c50951c9e14db9da71a7143587",
        "ENGINE_IDENTITY",
    )
    if args.count_proof:
        _require(len(args.products) == 1 and len(args.years) == 1, "COUNT_PROOF_SCOPE")
        # The original minute, five and period adapters share this set.
        # Each enforces the per-day submission count as well as the lot limit.
        BOUNDED.add(args.products[0])
    for p in args.products:
        for year in args.years:
            for f in args.frequencies:
                try:
                    with bundle_access(bundle):
                        study(p, year, f, args)
                except Exception as e:
                    print(
                        p,
                        year,
                        f,
                        "BLOCK",
                        getattr(e, "code", type(e).__name__),
                        getattr(e, "trading_day", None),
                        [
                            (Path(x.filename).name, x.lineno)
                            for x in traceback.extract_tb(e.__traceback__)[-4:]
                        ],
                    )


if __name__ == "__main__":
    main()
