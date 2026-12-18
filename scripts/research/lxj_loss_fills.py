"""Reconcile the 1-tick managed matched sample against native fills and annual statements."""

import csv
from datetime import date
from decimal import Decimal as D, localcontext
from functools import lru_cache
from hashlib import sha256

from lxj_annual_report import REPORT, HOME
from lxj_period_report import HOME as PERIOD, PRIOR, PERIODS
from lxj_managed_report import reconstruct
from lxj_annual_calendar import load
from lxj_report import GUIDED_PRODUCTS, require, read, digest, execution_tick, write

LOSS = HOME / "loss"
PINS = {
    "完整账户交易轮次": "bb8dfafd8b3172e61b6bab7d7940b0dbd196f054c8caaa4e43f67b0ddee38f1f",
    "年度账户核对": "7954d8bedb938b5b4bb8d5c9bbaf0b177fccd6dc97c05f3ad8057d4df8d84583",
    "滑点与退出差额": "5f1601af1a66bf06618732fedfc65bec3ed4ac046def6f858a2506f59a84dc57",
    "策略年度对照": "d02ab09ad623367b67d4618b06a762cd0a9cddde886e62afa5bf7ea9be329187",
}


def rows(name):
    path = REPORT / (name + ".csv")
    require(sha256(path.read_bytes()).hexdigest() == PINS[name], "ANNUAL_DRIFT " + name)
    with path.open(encoding="utf-8-sig") as f:
        yield from csv.DictReader(f)


def main_sample(r):
    return r["组别"] == "managed" and r["每边跳数"] == r["三年五周期配对"] == "1"


@lru_cache(maxsize=6)
def source(y, f, p):
    root = HOME / str(y) if y != 2026 else (PRIOR if f in PERIODS[:2] else PERIOD)
    s = load(p, y)
    x = read(root / f / "signals" / (p + ".gz"))
    data = x["data"]
    require(x["sha"] == digest(data) and data["input_sha256"] == digest(s), "PLAN_SHA")
    owners = {r["trading_day"]: r["contract"] for r in s["rank1"]}
    plans = {(k, c, tm): v for k, c, d, tm, *v in data["plans"] if owners[d] == c}
    require(len(plans) == len(data["plans"]), "PLAN_COUNT")
    return root / f, x, owners, plans


def reward(side, px, stop, target):
    risk = (px - stop) * side
    gain = (target - px) * side
    if risk <= 0:
        return "已到止损外"
    if gain <= 0:
        return "已到目标外"
    return "仍满足2倍" if gain >= risk * 2 else "不足2倍"


def bridge(fills, attempts, mult, tick):
    """Signed cash flows at each observed minute open, with actual quantities held fixed."""
    gross = slip = fees = initial_gap = stop_gap = first_gap = D(0)
    a = attempts[fills[0]["signal_id"]]
    side = a["side"]
    stop, target, ref = map(D, [a["stop"], a["target"], a["reference"]])
    initial = fills[0]
    px = D(initial["price"])
    require(reward(side, ref, stop, target) == "仍满足2倍", "SIGNAL_RISK")
    for fill in fills:
        sign = 1 if fill["side"] == "BUY" else -1
        units = fill["quantity"] * mult
        actual, base = map(D, (fill["price"], fill["reference_open"]))
        require((actual - base) * sign == tick, "SLIPPAGE")
        gross -= sign * base * units
        slip += sign * (actual - base) * units
        fees += D(fill["fee"])
        if fill["role"] == "SIGNAL_OPEN":
            initial_gap = (base - ref) * side * units
        elif fill["role"] == "STOP":
            stop_gap = (stop - base) * side * units
        elif fill["role"] in ("FIRST", "TARGET"):
            first_gap = (target - base) * side * units
    return dict(
        形态=a["branch"],
        信号价=ref,
        初始止损=stop,
        首笔参考开盘=D(initial["reference_open"]),
        最小变动=tick,
        入场后盈亏比=reward(side, px, stop, target),
        参考开盘毛额=gross,
        滑点折额=slip,
        手续费=fees,
        净额=gross - slip - fees,
        信号至入场偏移成本=initial_gap,
        止损至执行偏移成本=stop_gap,
        首目标至执行偏移成本=first_gap,
        成交笔数=len(fills),
    )


def account(row):
    uid = row["账户ID"]
    y = int(row["年度"])
    p = row["代码"].lower()
    k = int(row["策略"])
    f = row["周期"]
    root, x, owners, plans = source(y, f, p)
    raw = read(root / "accounts" / f"{p}-{k}-1-managed-{uid}.gz")
    snap, r = raw["snapshot"], raw["result"]
    require(
        uid == raw["run_id"] == digest(snap)
        and raw["sha"] == digest(r)
        and snap["source"] == x["sha"]
        and [v[:2] for v in snap["native"]] == x["data"]["native"]
        and (
            snap["product"],
            snap["formula"],
            snap["frequency"],
            snap["mode"],
            snap["slippage"],
        )
        == (p, k, f, "managed", 1),
        "RUN_ID",
    )
    with localcontext() as ctx:
        ctx.prec = 40
        meta, cycles, _ = reconstruct(snap, r, owners, plans)
    require(
        meta["净额"] == D(row["净额"])
        and meta["轮数"] == int(row["轮数"])
        and meta["手续费"] == D(row["手续费"]),
        "ANNUAL_ACCOUNT",
    )
    rep = r["report"]
    attempts = {a["signal_id"]: a for a in rep["attempts"]}
    entries = [a for a in attempts.values() if a["role"] == "SIGNAL_OPEN"]
    fills = rep["native_fills"]
    expected = iter(cycles.values())
    rows_out = []
    legs = []
    qty = 0
    for fill in fills:
        qty += fill["quantity"] * (1 if fill["position_effect"] == "OPEN" else -1)
        legs.append(fill)
        if qty:
            continue
        rec = next(expected)
        tick = execution_tick(p, date.fromisoformat(rec["交易日"]))
        stats = bridge(legs, attempts, GUIDED_PRODUCTS[p].multiplier, tick)
        require(
            all(rec[a] == stats[a] for a in ("手续费", "净额"))
            and rec["毛额"] == stats["参考开盘毛额"] - stats["滑点折额"],
            "BRIDGE",
        )
        rows_out.append(
            dict(
                账户ID=uid,
                初始信号=rec["初始信号"],
                合约=rec["合约"],
                入场时刻=rec["入场时刻"],
                终结时刻=rec["终结时刻"],
                最终原因=rec["最终原因"],
                **stats,
            )
        )
        legs = []
    require(
        not legs and len(rows_out) == len(cycles) <= len(entries) <= int(row["计划数"]),
        "ENTRY_COUNTS",
    )
    audit = {
        key: row[key]
        for key in [
            "年度",
            "代码",
            "策略",
            "名称",
            "周期",
            "账户ID",
            "计划数",
            "轮数",
            "净额",
        ]
    }
    audit.update(
        开仓意图=len(entries),
        有委托意图=sum(bool(a["orders"]) for a in entries),
        开仓未成交意图=len(entries) - len(cycles),
        行情摘要=digest(x["data"]["native"]),
    )
    return rows_out, audit


def main():
    LOSS.mkdir(parents=True, exist_ok=True)
    facts = []
    audits = []
    for row in rows("年度账户核对"):
        if not main_sample(row):
            continue
        events, entry = account(row)
        facts.extend(events)
        audits.append(entry)
        if len(audits) % 300 == 0:
            print(len(audits), len(facts), flush=True)
    require(len(facts) == 66964 and len(audits) == 4800, "MAIN_SIZE")
    for title, data in [("原生成交拆分", facts), ("入场核对", audits)]:
        temp = LOSS / (title + ".tmp")
        write(temp, data)
        temp.replace(LOSS / (title + ".csv"))
    print("verified", len(audits), len(facts), sum(v["成交笔数"] for v in facts))


if __name__ == "__main__":
    main()
