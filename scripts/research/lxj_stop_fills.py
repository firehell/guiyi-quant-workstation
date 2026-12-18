"""Read back native stop executions for the previous matched cohort."""

from collections import defaultdict
from decimal import Decimal as D
from datetime import timedelta

from lxj_loss_fills import source
from lxj_report import GUIDED_PRODUCTS, DT, digest, read, write
from lxj_stop_paths import OUT, check, identify, key, stops


def account(trades):
    first = trades[0]
    p = first["代码"].lower()
    y = int(first["年度"])
    freq = first["周期"]
    uid = first["账户ID"]
    k = int(first["策略"])
    root, x, owners, plans = source(y, freq, p)
    raw = read(root / "accounts" / f"{p}-{k}-1-managed-{uid}.gz")
    snap = raw["snapshot"]
    result = raw["result"]
    check(
        uid == raw["run_id"] == digest(snap)
        and raw["sha"] == digest(result)
        and snap["source"] == x["sha"]
        and [v[:2] for v in snap["native"]] == x["data"]["native"]
        and (
            snap["product"],
            snap["formula"],
            snap["frequency"],
            snap["mode"],
            snap["slippage"],
        )
        == (p, k, freq, "managed", 1),
        "NATIVE_SOURCE",
    )
    report = result["report"]
    attempts = {a["signal_id"]: a for a in report["attempts"]}
    data = {key(r): r for r in trades}
    prev = None
    for f in report["native_fills"]:
        if f["role"] == "STOP":
            check(prev is not None and prev["role"] == "SIGNAL_OPEN", "STOP_LEGS")
            opening = attempts[prev["signal_id"]]
            closing = attempts[f["signal_id"]]
            c = f["contract"]
            end = opening["signal_bar_end"]
            r = data.pop((uid, c, end))
            side = 1 if r["方向"] == "多" else -1
            qty = int(r["起始手数"])
            px = D(f["price"])
            entry = D(prev["price"])
            ref = D(f["reference_open"])
            tick = D(r["最小变动"])
            day = f["trading_day"]
            stop_at = DT(closing["signal_bar_end"])
            check(
                owners[day] == c == prev["contract"]
                and r["交易日"] == day == prev["trading_day"]
                and f["position_effect"] == "CLOSE_TODAY"
                and f["quantity"] == qty == prev["quantity"]
                and f["side"] == ("SELL" if side == 1 else "BUY")
                and opening["side"] == side
                and closing["role"] == "STOP"
                and plans[k, c, end]
                == [side, r["形态"], r["信号价"], r["初始止损"], r["第一目标"]],
                "NATIVE_CONTRACT",
            )
            check(
                f["modeled_fill_at"] == r["终结时刻"]
                and prev["modeled_fill_at"] == r["入场时刻"]
                and DT(prev["native_fill_at"]) <= stop_at
                and stop_at + timedelta(seconds=2)
                == DT(f["signal_available_at"])
                < DT(r["终结时刻"])
                < DT(f["native_fill_at"]),
                "STOP_CLOCK",
            )
            check(
                D(r["入场价"]) == entry
                and D(r["首笔参考开盘"]) == D(prev["reference_open"])
                and ref - side * tick == px
                and D(prev["fee"]) + D(f["fee"]) == D(r["手续费"])
                and side * (px - entry) * qty * GUIDED_PRODUCTS[p].multiplier
                - D(r["手续费"])
                == D(r["净额"]),
                "STOP_CASH",
            )
            yield dict(
                **identify(r),
                止损决策线末=closing["signal_bar_end"],
                平仓成交价=px,
                平仓参考价=ref,
                平仓回报时刻=f["native_fill_at"],
                平仓成交ID=f["native_trade_id"],
            )
        prev = f
    check(not data, "MISSING_STOP")


def main():
    groups = defaultdict(list)
    for r in stops():
        groups[r["账户ID"]].append(r)
    out = []
    for i, trades in enumerate(groups.values(), 1):
        out.extend(account(trades))
        if i % 300 == 0:
            print(i, len(out), flush=True)
    check(len(out) == 50014, "FILL_COUNT")
    tmp = OUT / "fills.tmp"
    write(tmp, out)
    tmp.replace(OUT / "fills.csv")
    print("verified", len(groups), len(out))


if __name__ == "__main__":
    main()
