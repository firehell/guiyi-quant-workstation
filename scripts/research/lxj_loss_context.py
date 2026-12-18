"""Join frozen annual fills to the original verified minute slices. No order simulation."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
import csv
import os
import sys
import sysconfig

ROOT = Path(__file__).resolve().parents[2]
HOME = ROOT / "output/lxj-3y"
DEST = HOME / "loss" / "context"
MIN = timedelta(minutes=1)


def regime(prices, side):
    if len(prices) < 31:
        return "开场不足31根", None
    delta = prices[-1] - prices[0]
    length = sum(abs(a - b) for a, b in zip(prices, prices[1:]))
    efficiency = abs(delta) / length if length else D(0)
    if efficiency < D("0.30"):
        return "震荡", efficiency
    return ("顺势" if side * delta > 0 else "逆势"), efficiency


def first_touch(bars, side, stop, target):
    for m in bars:
        hit_stop, hit_target = (
            (m.low <= stop, m.high >= target)
            if side == 1
            else (m.high >= stop, m.low <= target)
        )
        if hit_stop or hit_target:
            return (
                "同分钟双触"
                if hit_stop and hit_target
                else "先到止损"
                if hit_stop
                else "先到目标"
            )
    return "均未到"


def launch():
    from app.api.workstation_settings import PLUS, PROFILE, profile
    from app.runtime_handover import runtime_directory

    settings, _ = profile(runtime_directory() / PROFILE)
    exe = settings["GUIYI_BACKTEST_PLUS_PYTHON"]
    env = dict(os.environ, **{k: settings[k] for k in PLUS})
    env.update(HTDY_API_LIB=sysconfig.get_path("purelib"))
    os.execve(exe, [exe, "-B", "-u", __file__, "--native", *sys.argv[1:]], env)


def generate(y, p, trades):
    from lxj_native import bundle, bundle_access, preflight, NativeConfig
    from lxj_annual_calendar import load
    from lxj_report import require, digest, read, DT, write
    from lxj_model import group
    from app.backtest_center.execution_ticks import execution_tick

    selection = load(p, y)
    source = (
        (HOME / str(y) if y != 2026 else ROOT / "output/lxj-5m/1y")
        / "1m"
        / "signals"
        / (p + ".gz")
    )
    raw = read(source)
    require(
        raw["sha"] == digest(raw["data"])
        and raw["data"]["input_sha256"] == digest(selection),
        "CONTEXT_SOURCE",
    )
    pins = raw["data"]["native"]
    plans = {}
    for freq in {r["周期"] for r in trades}:
        base = (
            HOME / str(y)
            if y != 2026
            else ROOT
            / ("output/lxj-5m/1y" if freq in {"1m", "5m"} else "output/lxj-periods/1y")
        )
        packet = read(base / freq / "signals" / (p + ".gz"))
        require(
            packet["sha"] == digest(packet["data"])
            and packet["data"]["native"] == pins,
            "PLAN_PIN",
        )
        for k, c, d, at, side, branch, ref, stop, target in packet["data"]["plans"]:
            plans[freq, str(k), c, at] = (side, D(ref), D(stop), D(target))
    out = []
    byday = defaultdict(list)
    for r in trades:
        byday[r["交易日"]].append(r)
    with bundle_access(bundle):
        for z, (contract, pin) in zip(selection["segments"], pins, strict=True):
            require(contract == z["contract"], "SEGMENT")
            cfg = NativeConfig(
                contract,
                date.fromisoformat(z["warmup"]),
                date.fromisoformat(z["start"]),
                date.fromisoformat(z["through"]),
                D(1000000),
                D(1),
                1,
                "historical",
                signal_frequency="1m",
                strategy_id="lxj_original",
                minimum_order_size=True,
            )
            windows = {
                d: w
                for d, w in selection["sessions"].items()
                if z["warmup"] <= d <= z["through"]
            }
            packet = preflight(cfg, bundle, sessions=windows)
            require(packet.slice_hash == pin, "CONTEXT_SLICE")
            sessions = defaultdict(list)
            for m in packet.minutes.values():
                d, night = group(m)
                if z["start"] <= str(d) <= z["end"] and str(d) in byday:
                    sessions[d, night].append(m)
            for (day, night), bars in sessions.items():
                index = {m.end: i for i, m in enumerate(bars)}
                tick = execution_tick(p, day)
                for r in byday[str(day)]:
                    sig = DT(r["初始信号"])
                    if sig not in index:
                        continue
                    j = index[sig]
                    a = index[DT(r["入场时刻"]) + MIN]
                    b = index[DT(r["终结时刻"]) + MIN]
                    side = 1 if r["方向"] == "多" else -1
                    require(
                        r["合约"] == contract
                        and j < a < b
                        and bars[a].open + side * tick == D(r["入场价"]),
                        "MINUTE_JOIN",
                    )
                    # Only observations available when the original signal closed.
                    env, er = regime(
                        [m.close for m in bars[max(0, j - 30) : j + 1]], side
                    )
                    fwd = {}
                    for horizon in (5, 15, 30):
                        end = a + horizon - 1
                        fwd[f"方向{horizon}跳"] = (
                            (bars[end].close - bars[a].open) * side / tick
                            if end < len(bars)
                            else None
                        )
                    held = bars[a:b]
                    direction, ref, stop, target = plans[
                        r["周期"], r["策略"], contract, r["初始信号"]
                    ]
                    require(
                        side == direction
                        and ref == bars[j].close
                        and target == D(r["第一目标"]),
                        "PLAN_JOIN",
                    )
                    out.append(
                        dict(
                            账户ID=r["账户ID"],
                            初始信号=r["初始信号"],
                            合约=contract,
                            行情摘要=pin,
                            信号收盘=bars[j].close,
                            时段="夜盘" if night else "日盘",
                            场内第几分钟=j + 1,
                            环境=env,
                            效率=er,
                            持有分钟=b - a,
                            首触=first_touch(held, side, stop, target),
                            最低=min(m.low for m in held),
                            最高=max(m.high for m in held),
                            **fwd,
                        )
                    )
            packet.verify_unchanged()
    require(
        len(out) == len(trades)
        and len({(v["账户ID"], v["初始信号"]) for v in out}) == len(out),
        "CONTEXT_COUNT",
    )
    file = DEST / f"{y}-{p}.csv"
    tmp = file.with_suffix(".tmp")
    write(tmp, out)
    tmp.replace(file)
    print(y, p, len(out), len(pins), flush=True)


def main():
    DEST.mkdir(parents=True, exist_ok=True)
    rows = defaultdict(list)
    with (HOME / "report/完整账户交易轮次.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if (r["组别"], r["每边跳数"], r["三年五周期配对"]) == ("managed", "1", "1"):
                rows[int(r["年度"]), r["代码"].lower()].append(r)
    for (y, p), trades in sorted(rows.items()):
        if len(sys.argv) > 2 and p not in sys.argv[2:]:
            continue
        if (DEST / f"{y}-{p}.csv").exists():
            continue
        generate(y, p, trades)


if __name__ == "__main__":
    if "--native" not in sys.argv:
        launch()
    main()
