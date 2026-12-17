"""Higher-period decisions with unmodified Backtest Center 1m matching and settlement."""

import argparse
from collections import Counter
from dataclasses import replace
from decimal import Decimal as D, localcontext
from hashlib import sha256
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
    ROOT,
    DAY,
    GUIDED_PRODUCTS,
    BOUNDED,
    CFFEX_INDEX_PRODUCTS,
    MONEY_POLICY,
    BacktestError,
    run_engine,
    rollover_code_digest,
    intraday_endpoints,
    intraday_opening_slots,
    load_operational_products,
    bundle,
    bundle_access,
    mapping,
    NativeConfig,
    preflight,
    terms,
    execution_tick,
    _require,
    digest,
    encode,
)
from lxj_managed_native import ManagedLeg, order_bounds
from lxj_period import Period, candles, exposure, warmup
from lxj_five_native import FiveRun, FiveLeg
from lxj_model import group

OLD = ROOT / "output/lxj-5m/1y"
DEST = ROOT / "output/lxj-periods/1y"


def pin(file):
    return sha256(Path(__file__).with_name(file + ".py").read_bytes()).hexdigest()


def inputs(c, packet, bounds, until, freq):
    width = int(freq[:-1])
    multiplier = GUIDED_PRODUCTS[c.product].multiplier
    model = Period(multiplier)
    ends = intraday_endpoints(packet.sessions, freq)
    five = intraday_endpoints(packet.sessions, "5m")
    close = {(w.day, w.start.date() != w.day): w.end for w in packet.sessions}
    quotas = {
        d: intraday_opening_slots(
            tuple(w for w in packet.sessions if w.day == d), "15m"
        )
        for d in bounds
        if c.product in BOUNDED
    }
    data, extra, completed = {}, {}, {}
    warm = 0
    for bar, block in candles(
        (m for m in packet.minutes.values() if m.session.day <= until),
        five,
        ends,
        width,
    ):
        day = bar.session.day
        prev = model.last
        volume = D(sum(model.vol)) / 20
        ma, signals = model.step(
            bar, block, execution_tick(c.product, day), day >= c.start
        )
        if day < c.start:
            warm += 1
            continue
        completed[bar.end] = bar
        extra[bar.end] = (
            prev,
            volume,
            max(2 * model.tick, D(".15") * sum(model.ranges) / 14),
        )
        data[bar.end] = (ma, signals, model.elapsed, close[group(bar)])
        for k in signals:
            model.stats[f"{k}.signals"] += 1
    # Stop the independent replay at a true prefix before the last session.
    split = list(data)[len(data) // 2]
    check = Period(multiplier)
    checked = 0
    for bar, block in candles(
        (m for m in packet.minutes.values() if m.end <= split), five, ends, width
    ):
        d = bar.session.day
        result = check.step(bar, block, execution_tick(c.product, d), d >= c.start)
        if d >= c.start:
            _require(result == data[bar.end][:2], "PREFIX_DRIFT")
            checked += 1
    _require(
        all(model.seconds[key] == price for key, price in check.seconds.items()),
        "SECOND_TARGET_DRIFT",
    )
    return (
        (bounds, quotas, warm, data, model.stats, model.seconds, extra),
        completed,
        close,
        checked,
    )


class PeriodLeg(FiveLeg):
    def decide(self, last, m, rolling):
        bar = self.completed.get(last.end)
        if bar is None:
            return super().decide(last, m, rolling)
        if self.witness.side:
            if last.end < self.last_fill:
                return
            bar = exposure(
                bar,
                self.last_fill,
                self.packet.minutes,
                int(self.config.signal_frequency[:-1]),
            )
        return ManagedLeg.decide(self, bar, m, rolling)


class PeriodRun(FiveRun):
    leg_type = PeriodLeg


def prepare(p, freq):
    s = mapping(p, 1)
    old = json.loads(gzip.decompress((OLD / "5m" / "signals" / f"{p}.gz").read_bytes()))
    prev = old["data"]
    _require(
        digest(prev) == old["sha"]
        and prev["input_sha256"] == digest(s)
        and prev["model"] == pin("lxj_model"),
        "PIT_DRIFT",
    )
    calendar = json.loads((DEST / "calendar" / f"{p}.json").read_bytes())
    _require(
        calendar["sha"] == digest(calendar["data"])
        and calendar["data"]["input_sha256"] == digest(s),
        "CALENDAR",
    )
    all_sessions = calendar["data"]["sessions"] | s["sessions"]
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
            item = inputs(c, history, bounds, DAY(part["end"]), freq)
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
    print(
        p,
        "source check",
        len(seen),
        len(pins),
        pins == prev["native"],
        errors == prev["errors"],
        sorted(seen) == prev["days"],
        pins[0][1][:10],
        prev["native"][0][1][:10],
    )
    _require(
        pins == prev["native"]
        and errors == prev["errors"]
        and sorted(seen) == prev["days"]
        and len(set(v[0] for v in pins)) == len(pins),
        "NATIVE_DRIFT",
    )
    src = dict(
        input_sha256=digest(s),
        product=p,
        frequency=freq,
        calendar=calendar["sha"],
        extended=extended,
        period=pin("lxj_period"),
        prior_pins_match=pins == prev["native"],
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
    path = DEST / freq / "signals" / f"{p}.gz"
    path.parent.mkdir(exist_ok=True, parents=True)
    raw = encode(dict(data=src, sha=digest(src))).encode()
    if path.exists():
        _require(gzip.decompress(path.read_bytes()) == raw, "SIGNAL_DRIFT")
    else:
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(gzip.compress(raw, mtime=0))
        tmp.replace(path)
    return s, specs, data, src


def study(s, specs, data, src, args):
    p = s["product"]
    freq = src["frequency"]
    dest = DEST / freq / "accounts"
    dest.mkdir(exist_ok=True, parents=True)
    counts = src["stats"]
    source = {"sha": digest(src)}
    for mode in ["control", "managed"]:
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
                    terms = {c.contract: t for c, m, t in triples}
                    snap = dict(
                        product=p,
                        start=s["since"],
                        end=s["through"],
                        input_sha256=digest(s),
                        physical_contracts=list(terms),
                        money_policy=MONEY_POLICY,
                        decision_policy=f"lxj_{freq}_size10_{mode}_v1",
                        mode=mode,
                        five=pin("lxj_five"),
                        period=pin("lxj_period"),
                        five_runner=pin("lxj_five_native"),
                        parent=pin("lxj_managed_native"),
                        frequency=freq,
                        source=source["sha"],
                        original=sha256(
                            Path(__file__).with_name("lxj_native.py").read_bytes()
                        ).hexdigest(),
                        policy=sha256(
                            Path(__file__).with_name("lxj_management.py").read_bytes()
                        ).hexdigest(),
                        availability_policy="completed_plus_2_seconds",
                        formula=k,
                        slippage=tick,
                        capital=str(cfg.initial_capital),
                        runner=sha256(Path(__file__).read_bytes()).hexdigest(),
                        model=sha256(
                            Path(__file__).with_name("lxj_model.py").read_bytes()
                        ).hexdigest(),
                        rollover=rollover_code_digest(),
                        engine=specs[0][1].compatibility,
                        native=[
                            (c.contract, m.slice_hash, t.rows_sha256, t.artifact_sha256)
                            for c, m, t in triples
                        ],
                        counts=counts,
                        capacity_proof="15m_count" if p in BOUNDED else "1m",
                    )
                    uid = digest(snap)
                    path = dest / f"{p}-{k}-{tick}-{mode}-{uid}.gz"
                    if path.exists():
                        continue
                    run = PeriodRun(
                        cfg,
                        uid,
                        triples,
                        terms,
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
                        print(
                            p,
                            k,
                            tick,
                            "INTERRUPTED",
                            e.code,
                            len(run.fills),
                            len(run.settlements),
                        )
                        if not run.started or e.code not in (
                            "SESSION_CLOSE_UNFILLED",
                            "CANNOT_CERTIFY_DAILY_OPEN_COUNT",
                        ):
                            raise
                        res = dict(
                            error=e.code,
                            fills=run.fills,
                            settlements=run.settlements,
                            attempts=[a for l in run.legs for a in l.attempts],
                        )
                    tmp = path.with_suffix(".tmp")
                    tmp.write_bytes(
                        gzip.compress(
                            encode(
                                dict(
                                    run_id=uid,
                                    snapshot=snap,
                                    result=res,
                                    sha=digest(res),
                                )
                            ).encode(),
                            compresslevel=2,
                            mtime=0,
                        )
                    )
                    tmp.replace(path)
                    print(
                        p, k, tick, mode, uid[:10], len(run.fills), len(run.settlements)
                    )


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--years", type=int, choices=[1], default=1)
    parser.add_argument(
        "--models",
        type=int,
        nargs="+",
        choices=range(1, 10),
        default=list(range(1, 10)),
    )
    parser.add_argument("--ticks", type=int, nargs="+", choices=[1, 2], default=[1, 2])
    parser.add_argument("--frequency", choices=["15m", "30m", "60m"], required=True)
    parser.add_argument("products", nargs="*")
    args = parser.parse_args()
    scope = sorted(set(load_operational_products()) - CFFEX_INDEX_PRODUCTS)
    _require(len(scope) == 41 and set(args.products) <= set(scope), "SCOPE_DRIFT")
    with bundle_access(bundle):
        for p in args.products or scope:
            try:
                s, specs, data, src = prepare(p, args.frequency)
                if src["errors"]:
                    print(p, "MISSING_TERMS", len(src["errors"]), len(src["plans"]))
                    continue
                print(
                    p,
                    "OK",
                    len(specs),
                    len(src["plans"]),
                )
                if not args.check:
                    study(s, specs, data, src, args)
                del specs, data
            except Exception as e:
                import traceback

                print(
                    p,
                    "BLOCK",
                    getattr(e, "lxj_contract", "-"),
                    getattr(e, "code", type(e).__name__),
                    [
                        (Path(x.filename).name, x.lineno)
                        for x in traceback.extract_tb(e.__traceback__)[-4:]
                    ],
                )


if __name__ == "__main__":
    main()
