"""Observed paths from STOP execution open until the end of the same trading session."""

from collections import defaultdict
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path
import os
import sys
import sysconfig

HOME = Path(__file__).resolve().parents[2] / "output/lxj-3y"
OUT = HOME / "stop"
PIN = "f04a7a46b813b6a95a6723ece627e222eb99291589d1e1c27444a44c3517b031"
H = (5, 15, 30, 60)
MIN = timedelta(minutes=1)
DT = datetime.fromisoformat


def check(test, reason):
    if not test:
        raise ValueError(reason)


def stops():
    path = HOME / "loss/report/逐轮归因.csv"
    check(sha256(path.read_bytes()).hexdigest() == PIN, "INPUT_DRIFT")
    with path.open(encoding="utf-8-sig") as file:
        rows = [r for r in csv.DictReader(file) if r["最终原因"] == "STOP"]
    check(len(rows) == len({key(r) for r in rows}) == 50014, "COUNT")
    check(
        all(
            r["成交笔数"] == "2"
            and r["组别"] == "managed"
            and r["每边跳数"] == r["三年五周期配对"] == "1"
            for r in rows
        ),
        "SAMPLE",
    )
    return rows


def key(r):
    return r["账户ID"], r["合约"], r["初始信号"]


def identify(r):
    return {k: r[k] for k in ("账户ID", "合约", "初始信号")}


def path_metrics(bars, side, entry, target, risk):
    base = bars[0].open
    hits = {}
    # Each barrier is measured from a fixed level, with ties kept at minute granularity.
    high = low = base
    out = dict(平仓分钟开盘=base, 剩余分钟=len(bars), 场末时刻=bars[-1].end.isoformat())
    for n, m in enumerate(bars, 1):
        high = max(high, m.high)
        low = min(low, m.low)
        best, worst = (high, low) if side > 0 else (low, high)
        if side * (best - entry) >= 0:
            hits.setdefault("触入场", n)
        if side * (best - target) >= 0:
            hits.setdefault("触目标", n)
        if side * (best - base) >= risk:
            hits.setdefault("顺向一R", n)
        if side * (base - worst) >= risk:
            hits.setdefault("逆向一R", n)
        if side * (m.close - entry) >= 0:
            hits.setdefault("收复入场", n)
        if n in H:
            out[f"收盘{n}"] = m.close
            out[f"时刻{n}"] = m.end.isoformat()
    for n in H:
        out.setdefault(f"收盘{n}", "")
        out.setdefault(f"时刻{n}", "")
    out.update(场末收盘=bars[-1].close, 场内最高=high, 场内最低=low)
    for k in ("触入场", "触目标", "顺向一R", "逆向一R", "收复入场"):
        out[k] = hits.get(k, "")
    return out


def observe(r, bars, index, tick):
    from lxj_loss_context import first_touch

    s = 1 if r["方向"] == "多" else -1
    signal = index[DT(r["初始信号"])]
    a = index[DT(r["入场时刻"]) + MIN]
    b = index[DT(r["终结时刻"]) + MIN]
    entry, stop, ref, target = map(
        D, [r["入场价"], r["初始止损"], r["信号价"], r["第一目标"]]
    )
    risk = s * (ref - stop)
    check(
        signal < a < b
        and tick == D(r["最小变动"])
        and risk > 0
        and s * (target - ref) >= 2 * risk,
        "SEQUENCE",
    )
    check(
        bars[signal].close == ref
        and bars[a].open + s * tick == entry
        and b - a == int(r["持有分钟"]),
        "ENTRY",
    )
    held = bars[a:b]
    check(
        first_touch(held, s, stop, target) == r["首触"]
        and min(m.low for m in held) == D(r["最低"])
        and max(m.high for m in held) == D(r["最高"]),
        "HELD",
    )
    touched = next(
        i
        for i in range(a, b)
        if (bars[i].low <= stop if s == 1 else bars[i].high >= stop)
    )
    earlier = bars[signal + 1 : a]
    return dict(
        **identify(r),
        **path_metrics(bars[b:], s, entry, target, risk),
        触止损至平仓分钟=b - touched,
        首次碰止损分钟末=bars[touched].end.isoformat(),
        开仓前已触止损=int(
            any((m.low <= stop if s == 1 else m.high >= stop) for m in earlier)
        ),
        开仓前已触目标=int(
            any((m.high >= target if s == 1 else m.low <= target) for m in earlier)
        ),
    )


def generate(y, p, trades):
    from app.backtest_center.plus_inputs import NativeConfig, preflight
    from app.backtest_center.plus_bundle_access import bundle_access
    from app.backtest_center.execution_ticks import execution_tick
    from lxj_annual_calendar import load
    from lxj_report import read, digest, write
    from lxj_model import group

    selection = load(p, y)
    source = HOME / str(y) if y != 2026 else HOME.parent / "lxj-5m/1y"
    raw = read(source / "1m/signals" / (p + ".gz"))
    check(
        raw["sha"] == digest(raw["data"])
        and raw["data"]["input_sha256"] == digest(selection),
        "SOURCE",
    )
    owners = {r["trading_day"]: r["contract"] for r in selection["rank1"]}
    byday = defaultdict(list)
    for r in trades:
        check(owners[r["交易日"]] == r["合约"], "RANK1")
        byday[r["交易日"], r["时段"] == "夜盘"].append(r)
    found = []
    bundle = Path(os.environ["GUIYI_BACKTEST_PLUS_BUNDLE"])
    with bundle_access(bundle):
        for z, (contract, pin) in zip(
            selection["segments"], raw["data"]["native"], strict=True
        ):
            check(contract == z["contract"], "SEGMENT")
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
            check(packet.slice_hash == pin, "SLICE_DRIFT")
            groups = defaultdict(list)
            for m in packet.minutes.values():
                day, night = group(m)
                if z["start"] <= str(day) <= z["end"] and (str(day), night) in byday:
                    groups[str(day), night].append(m)
            for (day, night), bars in groups.items():
                index = {m.end: i for i, m in enumerate(bars)}
                check(
                    list(index) == sorted(index)
                    and len(index) == len(bars)
                    and bars[-1].end == bars[-1].session.end,
                    "SESSION_ORDER",
                )
                for r in byday[day, night]:
                    check(r["合约"] == contract and r["行情摘要"] == pin, "CONTRACT")
                    found.append(
                        observe(
                            r, bars, index, execution_tick(p, date.fromisoformat(day))
                        )
                    )
            packet.verify_unchanged()
    check(
        len(found) == len(trades)
        and {key(r) for r in trades} == {key(r) for r in found},
        "JOIN",
    )
    root = OUT / "paths"
    root.mkdir(parents=True, exist_ok=True)
    file = root / f"{y}-{p}.csv"
    tmp = file.with_suffix(".tmp")
    write(tmp, found)
    tmp.replace(file)
    print(y, p, len(found), flush=True)


def main():
    if "--native" not in sys.argv:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory

        settings, _ = profile(runtime_directory() / PROFILE)
        env = dict(os.environ, **{k: settings[k] for k in PLUS})
        env.update(HTDY_API_LIB=sysconfig.get_path("purelib"))
        exe = settings["GUIYI_BACKTEST_PLUS_PYTHON"]
        os.execve(exe, [exe, "-B", "-u", __file__, "--native", *sys.argv[1:]], env)
    sys.path.append(os.environ["HTDY_API_LIB"])
    groups = defaultdict(list)
    for r in stops():
        groups[int(r["年度"]), r["代码"].lower()].append(r)
    for (y, p), trades in sorted(groups.items()):
        if len(sys.argv) > 2 and p not in sys.argv[2:]:
            continue
        generate(y, p, trades)


if __name__ == "__main__":
    main()
