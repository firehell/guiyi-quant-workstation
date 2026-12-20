"""Isolated Plus shared-account extension and flat-start Paper-date controls."""

import gzip
import json
import os
from dataclasses import replace
from decimal import Decimal as D, localcontext
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
from tempfile import NamedTemporaryFile

ROOT = Path(__file__).resolve().parents[2]
if sys.argv[1:] == ["native"]:
    sys.path[:0] = [
        str(ROOT),
        str(ROOT / "services/quant-api"),
        str(ROOT / "packages/quant-core"),
    ]
    sys.path.append(os.environ["HTDY_API_LIB"])

from s9d_inputs import (  # noqa: E402
    OUT,
    PRODUCTS,
    DAY,
    START,
    END,
    read,
    require,
    error,
    put,
    digest,
    plan,
)
from htdy_portfolio import configurations  # noqa: E402
from guiyi_quant.htdy_paper.execution import LEGACY, INDEPENDENT  # noqa: E402

BUNDLE = OUT / "bundle"


def pack(h, source):
    import h5py
    import hdf5plugin  # noqa: F401
    import numpy as np
    from app.backtest_center.plus_inputs import BASE_FILES

    require(source.resolve() == source and BUNDLE.resolve() == BUNDLE)
    (BUNDLE / "algo").mkdir(parents=True, exist_ok=True)
    with h.bundle_access(source):
        for path in source.iterdir():
            if not path.is_file() or path.suffix not in {
                ".h5",
                ".pk",
                ".pkl",
                ".json",
                ".npy",
            }:
                continue
            target = BUNDLE / path.name
            require(path.resolve() == path and target.resolve() == target)
            if not target.exists():
                if subprocess.run(
                    ["/bin/cp", "-c", str(path), str(target)], stderr=subprocess.DEVNULL
                ).returncode:
                    shutil.copyfile(path, target)
            require(h.hashfile(target) == h.hashfile(path), "BASE_DRIFT")
        put("bundle-pin.json", {x: h.hashfile(BUNDLE / x) for x in BASE_FILES})
        for p in PRODUCTS:
            s = plan(p)
            for part in s["segments"]:
                c = part["contract"]
                name = f"h5/future/{c}.h5"
                target = BUNDLE / name
                require(
                    target.resolve() == target
                    and (source / name).resolve() == source / name
                    and c[:-4] == p.upper()
                    and c[-4:].isdigit()
                )
                raw = read(f"minute/{c}.json")
                starts = {}
                for i, row in enumerate(raw):
                    starts.setdefault(row[1], i)
                require(
                    list(starts)
                    == [
                        int(d.replace("-", ""))
                        for d in sorted(s["sessions"])
                        if part["warmup"] <= d <= part["through"]
                    ]
                )
                with h5py.File(source / name, "r") as schema:
                    dtype = schema["data"].dtype
                    require(
                        dtype.names
                        == (
                            "datetime",
                            "trading_date",
                            "open",
                            "high",
                            "low",
                            "close",
                            "volume",
                            "total_turnover",
                            "open_interest",
                        ),
                        "SCHEMA",
                    )
                    data = np.array([tuple(row) for row in raw], dtype=dtype)
                    index = np.array(list(starts.items()), dtype=schema["index"].dtype)
                if not target.exists():
                    target.parent.mkdir(exist_ok=True, parents=True)
                    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
                        with h5py.File(tmp, "w") as f:
                            f.create_dataset("data", data=data)
                            f.create_dataset("index", data=index)
                    Path(tmp.name).replace(target)
                with h5py.File(target, "r") as f:
                    require(
                        np.array_equal(data, f["data"][:])
                        and np.array_equal(index, f["index"][:])
                    )
                put(
                    f"identity/{c}.json",
                    dict(
                        raw=digest(raw),
                        h5=h.hashfile(target),
                        days=len(index),
                        bars=len(data),
                    ),
                )
                print("packed", c, len(index), len(data), flush=True)


def signals(p, freq, start):
    from datetime import datetime

    s = read(f"signal/{p}-{freq}.json")
    original = plan(p)
    if freq == "60m":
        require(s == original)
    require(
        s["rank1"] == original["rank1"]
        and s["product"] == p
        and s["frequency"] == freq
        and s["sessions"] == original["sessions"]
    )
    require(start in (START, "2026-12-17"))
    if start == START:
        return s
    s["since"] = start
    s["rank1"] = [r for r in s["rank1"] if r["trading_day"] >= start]
    s["segments"] = [v for v in s["segments"] if v["end"] >= start]
    s["segments"][0]["start"] = start
    s["signals"] = [r for r in s["signals"] if s["history"][r[0]][1] >= start]
    require(
        len(s["rank1"]) == 2
        and s["rank1"][0]["contract"] == s["segments"][0]["contract"]
    )
    require(
        all(datetime.fromisoformat(s["history"][r[0]][0]).tzinfo for r in s["signals"])
    )
    return s


def prepare(h, p, freq, start):
    from s9d_terms import terms

    s = signals(p, freq, start)
    require(h.index_combination_admitted(p, "htdy_60m", freq))
    specs = []
    for part in s["segments"]:
        c = part["contract"]
        cfg = h.NativeConfig(
            c,
            DAY(part["warmup"]),
            DAY(part["start"]),
            DAY(part["through"]),
            D(200000),
            D(1),
            1,
            "historical",
            signal_frequency=freq,
            strategy_id="htdy_" + freq + "_prefix_research",
            minimum_order_size=True,
        )
        sessions = {
            d: w
            for d, w in s["sessions"].items()
            if part["warmup"] <= d <= part["through"]
        }
        print("verify", start, c, freq, flush=True)
        packet = h.preflight(cfg, BUNDLE, sessions=sessions)
        h.validate_bars(cfg, packet, part)
        cost = terms(h, cfg, packet)
        specs.append((cfg, packet, cost))
    return s, specs


def legacy_classes(h):
    # v1 used the range check and next callback for retries. The 1 tick is part
    # of the matched price so the independent (v2) debit must not be installed.
    class RangeLeg(h.Leg):
        def execution_cost_per_lot(self):
            return D(0)

        def record_native_fill(self, event):
            # The center's price-slippage branch takes no independent cost
            # argument. It validates the trade price, fee and commission.
            row = h.HTDYLeg.record_native_fill(self, event)
            require("execution_cost" not in row and self.config.slippage_ticks == 1)
            row.update(commission=row["fee"], execution_cost="0")
            return row

        def submit(self, minute, attempt, opening):
            self.manager.parent.queue.append(
                (
                    opening,
                    self.config.product,
                    self,
                    minute,
                    attempt,
                    self.previous_quote,
                )
            )

    class RangeShared(h.Shared):
        def init(self, ctx):
            from rqalpha.const import INSTRUMENT_TYPE

            super().init(ctx)
            kind = INSTRUMENT_TYPE.FUTURE
            decider = self.env.get_transaction_cost_decider(kind)
            require(
                isinstance(decider, h.CostDecider) and self.config.slippage_ticks == 1
            )
            self.env.set_transaction_cost_decider(kind, decider.original)

    return type("RangeSleeve", (h.Sleeve,), {"leg_type": RangeLeg}), RangeShared


def execute(h, group, params, data, start, policy):
    range_mode = policy == LEGACY
    require((range_mode and params["slip"] == 1) or policy == INDEPENDENT)
    sleeve, shared = legacy_classes(h) if range_mode else (h.Sleeve, h.Shared)
    count = 12 if start == START else 2

    class Extension(shared):
        expected_days = count

    src = {p: data[p, params["frequencies"][p]] for p in PRODUCTS}
    snap = dict(
        params,
        group=group,
        capital="200000",
        policy=policy,
        since=start,
        through=END,
        initial="flat",
        study="s9d_extension_v1",
        native=h.code_digest("signed_futures"),
        rollover=h.rollover_code_digest(),
        adapters={
            f: h.hashfile(ROOT / f"scripts/research/{f}.py")
            for f in (
                "s9d_inputs",
                "s9d_gaps",
                "s9d_native",
                "s9d_terms",
                "htdy_portfolio",
                "htdy_portfolio_native",
                "phase1_donchian_native",
                "phase1_paired_native",
                "htdy_portfolio_risk",
            )
        },
        inputs={
            p: dict(
                signal=digest(s),
                slices=[
                    [cfg.contract, m.snapshot(), cost.artifact_sha256]
                    for cfg, m, cost in specs
                ],
            )
            for p, (s, specs) in src.items()
        },
    )
    snap["input_sha256"] = digest(snap["inputs"])
    uid = digest(snap)
    target = OUT / "native" / uid
    require(target.resolve() == target)
    target.parent.mkdir(exist_ok=True)
    path = target.with_suffix(".minutes.gz")
    report = target.with_suffix(".json.gz")
    require(not path.is_symlink() and not report.is_symlink())
    if not report.exists():
        books = {}
        for p, (s, specs) in src.items():
            specs = [
                (replace(cfg, slippage_ticks=int(range_mode)), m, cost)
                for cfg, m, cost in specs
            ]
            cfg = replace(specs[0][0], end=DAY(END))
            books[p] = sleeve(
                cfg,
                uid,
                specs,
                {c.contract: f for c, m, f in specs},
                s["segments"],
                s["rank1"],
                snap,
                lambda _: None,
                params=(),
                direction=params["modes"][p],
                inputs=s,
            )
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            with gzip.open(tmp, "wt", compresslevel=2) as stream:
                result = h.run_engine(Extension(books, snap, stream))
        Path(tmp.name).replace(path)
        result["minute_sha"] = h.hashfile(path)
        result = json.loads(json.dumps(result, default=str, allow_nan=False))
        with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            with gzip.open(tmp, "wt", compresslevel=3) as f:
                f.write(
                    h.encode(
                        dict(
                            run_id=uid, snapshot=snap, result=result, sha=digest(result)
                        )
                    )
                )
        Path(tmp.name).replace(report)
    with gzip.open(report) as f:
        r = json.load(f)
    result = r["result"]
    require(
        r["run_id"] == digest(r["snapshot"]) == uid
        and r["sha"] == digest(result)
        and h.hashfile(path) == result["minute_sha"]
    )
    require(
        [row["day"] for row in result["daily"]]
        == read("calendar.json")[-1 - count : -1]
    )
    print(
        "DONE",
        group,
        policy,
        start,
        params["slip"],
        uid[:10],
        len(result["fills"]),
        result["daily"][-1]["after"]["equity"],
        flush=True,
    )
    return uid


def main():
    if sys.argv[1:] == []:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory

        v, _ = profile(runtime_directory() / PROFILE)
        exe = v["GUIYI_BACKTEST_PLUS_PYTHON"]
        os.execve(
            exe,
            [exe, "-B", "-u", __file__, "native"],
            {
                **os.environ,
                **{k: v[k] for k in PLUS},
                "HTDY_API_LIB": sysconfig.get_path("purelib"),
                "S9_BUNDLE": v["GUIYI_BACKTEST_PLUS_BUNDLE"],
                "GUIYI_BACKTEST_PLUS_BUNDLE": str(BUNDLE),
            },
        )
    require(sys.argv[1:] == ["native"])
    import htdy_portfolio_native as h

    h.archived_contract()
    pack(h, Path(os.environ["S9_BUNDLE"]))
    ids = []
    with h.bundle_access(BUNDLE), localcontext(h.MONEY_CONTEXT):
        for start in (START, "2026-12-17"):
            data = {(p, "60m"): prepare(h, p, "60m", start) for p in PRODUCTS}
            data["zn", "5m"] = prepare(h, "zn", "5m", start)
            for group in ("A", "B"):
                for _, params in configurations(
                    ["--group", group, "--ticks", "1", "2"]
                ):
                    for policy in (
                        [LEGACY, INDEPENDENT] if params["slip"] == 1 else [INDEPENDENT]
                    ):
                        if start != START and policy != LEGACY:
                            continue
                        ids.append(execute(h, group, params, data, start, policy))
    require(len(set(ids)) == len(ids) == 8)
    put("runs.json", ids)


if __name__ == "__main__":
    sys.excepthook = lambda t, e, tb: print(
        "FAIL",
        error(e),
        str(e) if isinstance(e, ValueError) and str(e).isidentifier() else "",
        flush=True,
    )
    main()
