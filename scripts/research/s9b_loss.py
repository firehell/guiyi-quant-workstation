"""9.3: read verified per-instrument Plus runs, never synthesize a fill or a stop."""

import csv
import gzip
import json
import re
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.backtest_center.codec import digest
from app.backtest_center.ao_delivery import CLOSE_ROLE

ROOT = Path(__file__).resolve().parents[2]

SOURCE = ROOT / "output/htdy43-complete-20261218"
OUT = ROOT / "output/sprint9/loss"
CAUSES = (
    "cost",
    "roll",
    "delivery",
    "giveback",
    "early_reversal",
    "long_hold",
    "other",
)
FEATURES = (
    "countertrend",
    "high_lots",
    "severe",
    "giveback",
    "roll",
    "delivery",
    "cost",
    "conflict",
)


def check(value, name):
    if not value:
        raise ValueError(name)


def rows(path):
    check(path.resolve() == path, "INVALID_PATH")
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write(name, data):
    check(OUT.resolve() == OUT and data, "OUTPUT")
    with NamedTemporaryFile(
        "w", dir=OUT, encoding="utf-8-sig", newline="", delete=False
    ) as f:
        writer = csv.DictWriter(f, fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)
    Path(f.name).replace(OUT / (name + ".csv"))


def classify(t):
    if t["net"] >= 0:
        return ""
    for key in CAUSES[:4]:
        if t[key]:
            return key
    if 0 < t["bars"] <= 3 and t["best_move"] <= 0:
        return "early_reversal"
    return "long_hold" if t["bars"] >= 20 else "other"


def load_run(row):
    path = ROOT / row["原件"]
    check(
        path.resolve() == path and path.is_relative_to(ROOT / "output"),
        "INVALID_RUN_PATH",
    )
    data = path.read_bytes()
    check(sha256(data).hexdigest() == row["SHA256"], "FILE_DRIFT")
    run = json.loads(gzip.decompress(data))
    check(
        digest(run["snapshot"]) == run["run_id"] == row["RunID"]
        and run["sha"] == digest(run["result"]),
        "RUN_DRIFT",
    )
    p = row["代码"].lower()
    check(re.fullmatch("[a-z]{1,2}", p), "PRODUCT")
    folder = (
        SOURCE / "signal"
        if p in "a eb eg jd ic im ps".split()
        else ROOT / "output/htdy60-43-3y-20261215"
    )
    path = folder / (p + ".json")
    check(path.resolve() == path, "INVALID_SIGNAL_PATH")
    src = json.loads(path.read_bytes())["payload"]
    check(
        digest(src) == run["snapshot"]["signal_sha256"] and src["product"] == p,
        "SIGNAL_DRIFT",
    )
    return run["result"], src


def path_stats(seg, signals, t, entry, end, role):
    # Same completed physical path and opening ATR as the 19 Dec UR analysis.
    side = 1 if t["direction"] == "LONG" else -1
    bars, index = seg
    k = index[entry]
    check(
        k >= 20 and signals[t["contract"], entry] == ["buy" if side > 0 else "sell"],
        "ENTRY",
    )
    atr = (
        sum(
            max(bars[i][1], bars[i - 1][3]) - min(bars[i][2], bars[i - 1][3])
            for i in range(k - 19, k + 1)
        )
        / 20
    )
    check(atr > 0, "ATR")
    closes = [b[3] for b in bars[k - 20 : k + 1]]
    change = side * (closes[-1] - closes[0])
    distance = sum(abs(x - y) for x, y in zip(closes, closes[1:]))
    ep, xp = D(t["entry_price"]), D(t["exit_price"])
    moves, conflicts = [], 0
    en, ex = datetime.fromisoformat(t["entry_at"]), datetime.fromisoformat(t["exit_at"])
    check(entry < en < ex, "CHRONOLOGY")
    for at, _, _, cl in bars[k + 1 :]:
        if at >= ex or (role == "REVERSE_CLOSE" and at > end):
            break
        if at > en and (t["contract"], at) in signals:
            moves.append(side * (cl - ep))
            conflicts += len(signals[t["contract"], at]) > 1
    best = max(moves, default=D(0))
    adverse = (ep - xp) * side
    return dict(
        atr=atr,
        bars=len(moves),
        best_move=best,
        worst_move=min(moves, default=D(0)),
        countertrend=int(change < 0 and -change >= D("0.4") * distance),
        high_lots=int(t["quantity"] > 1),
        severe=int(role == "REVERSE_CLOSE" and len(moves) >= 20 and adverse * 10 >= ep),
        giveback=int(best >= 2 * atr and adverse >= 0),
        roll=int(role == "ROLL_CLOSE_OLD"),
        delivery=int(role == CLOSE_ROLE),
        cost=int(D(t["net_pnl"]) < 0 <= D(t["net_pnl"]) + D(t["fees"])),
        conflict=int(conflicts > 0),
    )


def audit(row, risk):
    r, src = load_run(row)
    report = r["report"]
    fills = {f["native_trade_id"]: f for f in report["native_fills"]}
    attempts = {
        o["native_order_id"]: a
        for a in report["attempts"]
        for o in a["orders"]
        if o["filled"]
    }
    signals = {
        (c, datetime.fromisoformat(src["history"][i][0])): m
        for i, c, m in src["signals"]
    }
    segments = []
    for s in src["segments"]:
        bars = [
            (datetime.fromisoformat(b[0]), D(b[2]), D(b[3]), D(b[4]))
            for b in s["signal_bars"]
        ]
        segments.append((s, (bars, {b[0]: j for j, b in enumerate(bars)})))
    ident = dict(product=row["代码"], tick=int(row["单边跳"]), window=row["窗口"])
    values, opened = [], D(0)
    for t in r["trades"]:
        if t["status"] == "OPEN":
            opened += D(t["unrealized_pnl"]) - D(t["fees"])
            continue
        f, g = fills[t["native_entry_id"]], fills[t["native_exit_id"]]
        a, z = attempts[f["native_order_id"]], attempts[g["native_order_id"]]
        check(
            t["status"] == "CLOSED"
            and f["contract"] == t["contract"] == g["contract"]
            and (
                z["role"] in ("ROLL_CLOSE_OLD", "REVERSE_CLOSE")
                or (z["role"] == CLOSE_ROLE and row["代码"] == "AO")
            ),
            "TRADE",
        )
        (seg,) = [
            v
            for s, v in segments
            if s["contract"] == t["contract"]
            and s["start"] <= f["trading_day"] <= s["end"]
        ]
        path = path_stats(
            seg,
            signals,
            t,
            datetime.fromisoformat(a["signal_bar_end"]),
            datetime.fromisoformat(z["signal_bar_end"]),
            z["role"],
        )
        if ident["tick"] == 1:
            prior = risk.pop((row["RunID"], t["trade_id"]))
            check(
                D(prior["净损益"]) == D(t["net_pnl"])
                and D(prior["ATR20"]) == path["atr"]
                and int(prior["持仓线数"]) == path["bars"]
                and int(prior["同类大亏"]) == path["severe"]
                and D(prior["最好顺行ATR"])
                == round(path["best_move"] / path["atr"], 4),
                "RISK_DRIFT",
            )
        item = dict(
            **ident,
            run_id=row["RunID"],
            trade_id=t["trade_id"],
            contract=t["contract"],
            direction=t["direction"],
            lots=t["quantity"],
            entry=t["entry_at"],
            exit=t["exit_at"],
            role=z["role"],
            net=D(t["net_pnl"]),
            fees=D(t["fees"]),
            **path,
        )
        values.append(dict(**item, cause=classify(item)))
    days = report["native_settlements"]
    reporting = sum(D(s.get("order_reporting_fees", "0")) for s in days)
    total = sum(v["net"] for v in values) + opened - reporting
    check(
        len(days) == int(row["天数"])
        and len(values) == int(row["已平"])
        and D(days[-1]["equity"]) == 1_000_000 + total
        and round(total, 2) == D(row["净利"]),
        "TOTAL",
    )
    extras = dict(
        net=total,
        open_net=opened,
        reporting=reporting,
        first=days[0]["trading_day"],
        last=days[-1]["trading_day"],
        run_id=row["RunID"],
        artifact=row["原件"],
        sha256=row["SHA256"],
    )
    return ident, values, extras


def summarize(ident, values):
    losses = [v for v in values if v["net"] < 0]
    wins = [v for v in values if v["net"] > 0]
    totals = dict(
        closed=len(values),
        wins=len(wins),
        losses=len(losses),
        loss_total=-sum(t["net"] for t in losses),
    )

    def subset(key, members):
        items = [v for v in members if v["net"] < 0]
        return dict(
            **ident,
            **key,
            count=len(items),
            loss=-sum(t["net"] for t in items),
            exposed=len(members),
            **totals,
        )

    parts = [
        subset({"cause": c}, [v for v in losses if v["cause"] == c]) for c in CAUSES
    ]
    flags = [subset({"feature": c}, [v for v in values if v[c]]) for c in FEATURES]
    check(
        sum(p["count"] for p in parts) == len(losses)
        and sum(p["loss"] for p in parts) == totals["loss_total"],
        "PARTITION",
    )
    return totals, parts, flags


def contrasts(values):
    worst = min(values, key=lambda v: v["net"])
    wins = [v for v in values if v["net"] > 0]
    check(worst["net"] < 0 and wins, "COMPARISON_MISSING")
    # Prefer the same contract and direction; break ties by lots then time.
    matched = min(
        wins,
        key=lambda v: (
            v["contract"] != worst["contract"],
            v["direction"] != worst["direction"],
            abs(v["lots"] - worst["lots"]),
            abs(
                (
                    datetime.fromisoformat(v["entry"])
                    - datetime.fromisoformat(worst["entry"])
                ).total_seconds()
            ),
        ),
    )
    return [
        dict(comparison=k, **v)
        for k, v in (
            ("worst", worst),
            ("matched_win", matched),
            ("best", max(wins, key=lambda v: v["net"])),
        )
    ]


def prior_studies(accounts):
    out = []
    for source, scope, variants in (
        ("htdy-six43-20261219/逐档对照.csv", "区间", "BCDEF"),
        ("htdy-strength3-20261219/对照.csv", "窗口", "GHJK"),
    ):
        path = ROOT / "output" / source
        file_hash = sha256(path.read_bytes()).hexdigest()
        for r in rows(path):
            if r[scope] != "主样本" or r["保护"] not in variants:
                continue
            key = r["品种"], int(r["单边跳"])
            check(accounts[key] == D(r["原净利"]), "CONTROL_DRIFT")
            out.append(
                dict(
                    product=key[0],
                    tick=key[1],
                    policy=r["保护"],
                    delta=D(r["增益"]),
                    dd_improvement_pp=D(r["回撤降幅百分点"]),
                    original_wins=int(r["原盈利"]),
                    changed_wins=int(r["原盈利"]) - int(r["原盈利完全一致"]),
                    recovered=D(r["原极端挽回"]),
                    source=source,
                    sha256=file_hash,
                )
            )
    check(
        len({(r["product"], r["tick"], r["policy"]) for r in out}) == len(out) == 454,
        "PRIOR_GRID",
    )
    return out


def main():
    risk = {
        (r["RunID"], r["交易ID"]): r
        for r in rows(ROOT / "output/htdy-ur-risk-20261219/逐笔风险.csv")
        if r["样本"] == "43品种"
    }
    summary, causes, flags, trades, comparisons = [], [], [], [], []
    for row in rows(SOURCE / "账户.csv"):
        if row["窗口"] == "近一年":
            continue
        check(row["窗口"] == ("最长" if row["代码"] == "PS" else "三年"), "WINDOW")
        ident, values, extra = audit(row, risk)
        totals, parts, features = summarize(ident, values)
        summary.append(ident | totals | extra)
        causes.extend(parts)
        flags.extend(features)
        trades.extend(values)
        comparisons.extend(contrasts(values))
        print(ident["product"], ident["tick"], totals, flush=True)
    accounts = {(r["product"], r["tick"]): r["net"] for r in summary}
    products = {r["product"] for r in summary}
    check(
        not risk
        and len(summary) == len(accounts) == 86
        and len(products) == 43
        and all((p, t) in accounts for p in products for t in (1, 2)),
        "GRID",
    )
    previous = prior_studies(accounts)
    pooled = []
    for tick in (1, 2):
        for win in ("三年", "最长", "全部"):
            sample = [
                v for v in trades if v["tick"] == tick and win in (v["window"], "全部")
            ]
            _, parts, features = summarize(dict(tick=tick, window=win), sample)
            for series, key in ((parts, "cause"), (features, "feature")):
                for v in series:
                    pooled.append(dict(kind=key, label=v.pop(key), **v))
    for name, data in (
        ("summary", summary),
        ("causes", causes),
        ("features", flags),
        ("trades", trades),
        ("comparison", comparisons),
        ("pooled", pooled),
        ("prior", previous),
    ):
        write(name, data)


if __name__ == "__main__":
    main()
