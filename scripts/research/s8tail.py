"""165-day flat-start extension, own directory, fixed A + JM V5, one shared native account per scenario."""

from dataclasses import replace
from contextlib import nullcontext
from decimal import Decimal as D, localcontext
import gc
import gzip
from io import TextIOWrapper
import json
import os
from pathlib import Path
import sys
import sysconfig
from tempfile import NamedTemporaryFile

if len(sys.argv) > 1 and sys.argv[1] == "native":
    sys.path.append(os.environ["HTDY_API_LIB"])

from s8tail_inputs import OUT, START, END, DAYS, selection
from s8_coverage import require
from app.backtest_center.codec import digest, encode

BUNDLE = OUT / "verified-bundle"
JM_SOURCE = OUT / "jm-original" / "bundle"


def start():
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory
    from app.research_center.htdy_portfolios import frozen_bundle

    values, _ = profile(runtime_directory() / PROFILE)
    exe = values["GUIYI_BACKTEST_PLUS_PYTHON"]
    prior = (
        Path(values["GUIYI_BACKTEST_PLUS_BUNDLE"]).parent
        / ".guiyi-plus-step2-20261203-9j9bq2bb/bundle"
    )
    os.execve(
        exe,
        [exe, "-B", "-u", __file__, "native"],
        {
            **os.environ,
            **{k: values[k] for k in PLUS},
            "HTDY_API_LIB": sysconfig.get_path("purelib"),
            "GUIYI_BACKTEST_PLUS_BUNDLE": str(BUNDLE),
            "SPRINT_HT": str(frozen_bundle(OUT.parents[1])),
            "SPRINT_JM": str(prior),
        },
    )


def prepare_bundle(p, evidence):
    require(BUNDLE.resolve() == BUNDLE and JM_SOURCE.resolve() == JM_SOURCE, "OUTPUT")
    JM_SOURCE.parent.mkdir(exist_ok=True)
    with (
        p.bundle_access(p.HT),
        p.bundle_access(p.JM),
        p.bundle_access(JM_SOURCE, exclusive=True),
        p.bundle_access(BUNDLE, exclusive=True),
    ):
        from app.backtest_center.plus_inputs import BASE_FILES

        require(JM_SOURCE == JM_SOURCE.resolve(), "JM_INPUT_PATH")
        for name in BASE_FILES:
            p.copy_verified(p.JM / name, JM_SOURCE / name)
        for path in p.HT.iterdir():
            if path.is_file():
                p.copy_verified(path, BUNDLE / path.name)
        for symbol in p.ht.PRODUCTS:
            data = json.loads((p.ht.INPUT / "60m" / (symbol + ".json")).read_bytes())[
                "payload"
            ]
            for part in data["segments"]:
                key = Path("h5/future") / (part["contract"] + ".h5")
                p.copy_verified(p.HT / key, BUNDLE / key)
        for row in evidence["legs"]:
            key = Path("h5/future") / (row["part"]["contract"] + ".h5")
            # The frozen JM daily data and the final physical minute file were archived separately.
            src = (
                OUT.parents[1] / "subing-v5-universe/prices/fresh/bundle"
                if key.name == "JM2701.h5"
                else p.JM
            )
            with p.bundle_access(src) if src != p.JM else nullcontext():
                require(
                    p.ht.hashfile(src / key) == evidence["files"][key.name], "JM_FILE"
                )
                p.copy_verified(src / key, JM_SOURCE / key)
                p.copy_verified(JM_SOURCE / key, BUNDLE / key)


def jm_inputs(p, evidence):
    from scripts.research import subing_v5_transfer as v, subing_v5_batch as batch
    from guiyi_quant.subing_original_risk27 import TICK

    legs, parts, pins = [], [], []
    for row in evidence["legs"]:
        cfg = p.jm.NativeConfig.from_effective(row["config"])
        c = cfg.contract
        require(
            cfg.product == "jm"
            and cfg.signal_frequency == "15m"
            and cfg.commission_multiplier == 1
            and not cfg.minimum_order_size
            and cfg.execution_delay_minutes == 0,
            "JM_CONFIG",
        )
        original = p.preflight(cfg, JM_SOURCE)
        packet = p.preflight(cfg, BUNDLE)
        require(
            packet.minutes == original.minutes
            and packet.days == original.days
            and packet.sessions == original.sessions,
            "JM_DATA",
        )
        costs = p.jm.DatedCosts.load(
            None,
            c,
            tuple(packet.days),
            signal_frequency="15m",
            verified_sessions=packet.sessions,
        )
        files = {
            **original.snapshot()["data_files"],
            c + ".dated_cost_profile.json": costs.artifact_sha256,
        }
        require(all(evidence["files"][k] == x for k, x in files.items()), "JM_SNAPSHOT")
        require(
            costs.quantity_limits
            and packet.days.keys() <= costs.quantity_limits.keys(),
            "JM_ORDER_LIMITS",
        )
        bounds = {d: (lo, lo, hi) for d, (lo, hi, _) in costs.quantity_limits.items()}
        require(
            all(lo == 1 and hi >= 4 for lo, _, hi in bounds.values()), "JM_ORDER_SIZE"
        )
        costs = replace(costs, minimum_market_bounds=bounds)
        parts.append(row["part"])
        legs.append(
            (
                replace(cfg, slippage_ticks=0, strategy_id="subing_jm15_V5"),
                packet,
                costs,
            )
        )
        pins.append([c, files, packet.slice_hash, costs.rows_sha256])
        print("native", c, len(packet.minutes), flush=True)
    rank = evidence["rank"]
    minutes, calendar, physical, minute_pins = batch.attach(
        "jm", evidence["item"], legs, rank, directory=OUT, expected_days=DAYS
    )
    stop = max(t for c, t in minutes) + TICK
    candidates = v.events(physical, legs, stop=stop)
    schedule = v.entry_schedule(candidates, "V5")
    require(
        all((s["contract"], at) in minutes for at, s in schedule.items()),
        "JM_APPLICATION",
    )
    info = dict(
        selection=digest(evidence),
        native=pins,
        minutes=minute_pins,
        events=list(schedule.values()),
        factors={k: part.identity for k, part in physical.items()},
    )
    print("JM verified", len(minutes), len(candidates), len(schedule))
    return legs, parts, rank, calendar, physical, schedule, minutes, info


def simulate(p, h, j, source, tick, label):
    from scripts.research import (
        subing_v5_transfer as v,
        subing_original_management84 as management,
    )
    from sprint_portfolio_audit import load, verify_retries, verify_decisions

    class Extension(p.Portfolio):
        expected_days = DAYS

    legs, parts, rank, calendar, physical, schedule, minutes, info = j
    inputs = dict(
        jm=info,
        ht={
            k: dict(
                pin=p.ht.PINS[k + ".60m"],
                payload=digest(s),
                rank=digest(r),
                slices=[
                    (
                        cfg.contract,
                        packet.slice_hash,
                        cost.rows_sha256,
                        cost.artifact_sha256,
                    )
                    for cfg, packet, cost in specs
                ],
            )
            for k, (s, specs, _, r) in h.items()
        },
    )
    snap = dict(
        policy="A_jm_V5_extension_flat_v1",
        window=[START, END],
        profile=label,
        capital=200000,
        slip=tick,
        max_margin="0.3" if label == "risk" else "1",
        max_positions=7,
        max_lots=100,
        risk_policy="none",
        delay=2,
        source=source,
        inputs=inputs,
        input_sha256=digest(inputs),
    )
    uid = digest(snap)
    path = OUT / f"{label}-{tick}-{uid}.json.gz"
    stream = OUT / (uid + ".minutes.gz")
    require(path.resolve() == path and stream.resolve() == stream, "ARCHIVE")
    if not path.exists():
        books = {
            k: p.book(
                200000,
                specs,
                segments,
                proof,
                snap,
                uid,
                p.ht.Sleeve,
                inputs=s,
                direction="both",
                params=(),
            )
            for k, (s, specs, segments, proof) in h.items()
        }
        b = books["jm"] = p.book(200000, legs, parts, rank, snap, uid, p.JMSleeve)
        policy = v.decisions(
            uid, "jm", tick, calendar, physical, schedule, p.quarter, management
        )
        policy.book = p.native.DecisionState(
            uid, replace(policy.book.policy, initial_cash=D(200000)), calendar=calendar
        )
        b.policy, b.schedule, b.minutes, b.applications = policy, schedule, minutes, []
        print("START", label, tick, uid, flush=True)
        with NamedTemporaryFile(dir=OUT) as tmp:
            with (
                gzip.GzipFile(
                    filename="", mode="wb", fileobj=tmp, mtime=0, compresslevel=1
                ) as gz,
                TextIOWrapper(gz, encoding="utf-8") as f,
            ):
                run = Extension(books, snap, f)
                result = p.ht.run_engine(run)
            tmp.flush()
            result["minute_sha"] = p.ht.hashfile(Path(tmp.name))
            if not stream.exists():
                os.link(tmp.name, stream)
            require(result["minute_sha"] == p.ht.hashfile(stream), "MINUTES_DRIFT")
        result = json.loads(json.dumps(result, default=str, allow_nan=False))
        data = encode(
            dict(run_id=uid, snapshot=snap, result=result, sha=digest(result))
        ).encode()
        with NamedTemporaryFile(dir=OUT) as tmp:
            tmp.write(gzip.compress(data, compresslevel=2, mtime=0))
            tmp.flush()
            os.link(tmp.name, path)
    raw = load(path)
    result = raw["result"]
    require(
        raw["run_id"] == uid and result["minute_sha"] == p.ht.hashfile(stream),
        "RUN_DRIFT",
    )
    verify_retries(result["attempts"])
    verify_decisions(info["events"], result["jm_applications"])
    require(
        [r["day"] for r in result["daily"]] == [r["trading_day"] for r in rank],
        "CALENDAR",
    )
    print(
        "DONE",
        label,
        tick,
        len(result["fills"]),
        result["daily"][-1]["after"]["equity"],
    )
    return path.name


def main():
    import sprint_portfolio_native as p
    import s8tail_ht
    from scripts.research import subing_original_management84, subing_v5_holding  # noqa: F401

    evidence = selection()
    require(
        encode(evidence).encode() == (OUT / "selection.json").read_bytes(),
        "INPUT_DRIFT",
    )
    prepare_bundle(p, evidence)
    with (
        p.bundle_access(JM_SOURCE),
        p.bundle_access(BUNDLE, exclusive=True),
        localcontext(p.ht.MONEY_CONTEXT),
    ):
        j = jm_inputs(p, evidence)
        h = {k: s8tail_ht.prepare(k, BUNDLE) for k in p.ht.PRODUCTS}
        source = {
            name: p.ht.hashfile(Path(mod.__file__))
            for name, mod in list(sys.modules.items())
            if name.startswith(
                (
                    "scripts.research.subing_",
                    "guiyi_quant.subing_",
                    "htdy_portfolio",
                    "phase1_",
                    "s8tail",
                    "app.backtest_center.",
                    "sprint_portfolio",
                    "__main__",
                )
            )
            and getattr(mod, "__file__", None)
        }
        results = []
        for tick in (1, 2):
            for label in ("risk", "both"):
                with localcontext(p.ht.MONEY_CONTEXT):
                    results.append(simulate(p, h, j, source, tick, label))
                gc.collect()
        from scripts.research.subing_v5_universe import seal

        seal(OUT / "runs.json", encode(results).encode())


if __name__ == "__main__":
    if len(sys.argv) == 1:
        start()
    main()
