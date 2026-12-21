"""第九批 A 线。只读已封存的回测中心账户，重建研究复核队列。"""

import csv
import gzip
import hashlib
import json
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory

from app.backtest_center.codec import digest

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "output"
MAIN = OUT / "htdy43-complete-20261218"
SIX = OUT / "htdy-six43-20261219"
OOS = OUT / "htdy4-oos-20261219"
ENTRY = OUT / "htdy-entry15-20261219"
TARGET = OUT / "sprint9/fit"
CAPITAL = D(1_000_000)
TICKS = ("1", "2")
VERSIONS = "ABCDEF"


def check(ok, why):
    if not ok:
        raise ValueError(why)


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def unique(rows, *fields):
    result = {}
    for row in rows:
        key = tuple(row[f] for f in fields)
        check(key not in result, f"重复键 {key}")
        result[key] = row
    return result


def original(row, *dirs):
    path = ROOT / row["原件"]
    check(
        path.parent in dirs
        and path.resolve() == path
        and path.name.endswith(row["RunID"] + ".json.gz"),
        "错误原件路径",
    )
    raw = path.read_bytes()
    check(
        hashlib.sha256(raw).hexdigest() == row["SHA256"], "原件摘要不匹配 " + path.name
    )
    return raw


def account(row, trades):
    obj = json.loads(gzip.decompress(original(row, MAIN, OUT / "sprint43/htdy")))
    s, r = obj["snapshot"], obj["result"]
    check(
        obj["sha"] == digest(r) and obj["run_id"] == digest(s) == row["RunID"],
        "原件身份漂移",
    )
    check(
        s["product"] == row["代码"].lower()
        and s["slip"] == int(row["单边跳"])
        and s["formula"] == "huotian_dayou_original_v0"
        and s["frequency"] == "60m"
        and s["execution_policy"] == "htdy_single_independent_cost_v3"
        and s["decision_policy"] == "htdy_32_completed_h1_terminal_reverse_minimum_v1"
        and s["availability_policy"] == "completed_plus_2_seconds"
        and D(s["capital"]) == CAPITAL,
        "研究口径不符",
    )
    days = r["report"]["native_settlements"]
    dates = [d["trading_day"] for d in days]
    check(
        dates == sorted(set(dates))
        and (dates[0], dates[-1], len(dates))
        == (row["首日"], row["末日"], int(row["天数"])),
        "日结日期不符",
    )
    equity = [CAPITAL]
    peak = CAPITAL
    drawdown = D(0)
    for d in days:
        check(D(d["previous_equity"]) == equity[-1], "日结断裂")
        equity.append(D(d["equity"]))
        peak = max(peak, equity[-1])
        drawdown = max(drawdown, 100 * (peak - equity[-1]) / peak)
    check(round(drawdown, 4) == D(row["最大回撤_pct"]), "最大回撤不符")
    index = unique(trades, "交易ID")
    check(len(index) == len(r["trades"]), "交易条数不符")
    for t in r["trades"]:
        x = index.pop((t["trade_id"],))
        net = (
            D(t["net_pnl"])
            if t["status"] == "CLOSED"
            else D(t["unrealized_pnl"]) - D(t["fees"])
        )
        check(
            net == D(x["扣费损益"])
            and t["status"] == x["状态"]
            and t["contract"] == x["合约"]
            and int(x["数量"]) == t["quantity"]
            and {"LONG": "多", "SHORT": "空"}[t["direction"]] == x["方向"]
            and t["entry_at"] == x["开仓"]
            and x["信号收线"] < x["开仓"],
            "逐笔与原件不符",
        )
    reporting = sum(D(d.get("order_reporting_fees", 0)) for d in days)
    check(
        sum(D(x["扣费损益"]) for x in trades) - reporting == equity[-1] - CAPITAL
        and round(equity[-1] - CAPITAL, 2) == D(row["净利"]),
        "逐笔净额与日结不符",
    )
    cash = [D(d["after"]["native_cash"]["repr"]) for d in days]
    closed = [D(x["扣费损益"]) for x in trades if x["状态"] == "CLOSED"]
    check(
        int(row["已平"]) == len(closed)
        and D(row["最大单亏"]) == round(min([0] + closed), 2)
        and D(row["去最大盈利"]) == round(equity[-1] - CAPITAL - max([0] + closed), 2)
        and D(row["前半净利"]) == round(equity[len(days) // 2] - CAPITAL, 2)
        and D(row["后半净利"]) == round(equity[-1] - equity[len(days) // 2], 2)
        and round(min(cash), 2) == D(row["最低可用"]),
        "账户统计不符",
    )
    return dict(
        dates=dates,
        equity=equity,
        margin=max(D(d["after"]["native_margin"]["repr"]) for d in days),
        fills=[
            (f["contract"], f["modeled_fill_at"], f["quantity"], f["side"])
            for f in r["report"]["native_fills"]
        ],
        source=s["input_sha256"],
    )


def rolling(p, dates, curves):
    """已见区间滚动诊断，训练及检验均为同一连续账户的权益变化。"""
    for i in range(242, len(dates) - 120, 121):
        train = [c[i] - c[i - 242] for c in curves]
        test = [c[i + 121] - c[i] for c in curves]
        yield dict(
            product=p,
            train_start=dates[i - 242],
            train_end=dates[i - 1],
            test_start=dates[i],
            test_end=dates[i + 120],
            train1=train[0],
            train2=train[1],
            test1=test[0],
            test2=test[1],
            train_positive=int(min(train) > 0),
            test_positive=int(min(test) > 0),
        )


def environment(p, pair):
    result = []
    for key in ("方向", "行情", "波动", "数量"):
        for value in sorted({t[key] for ts in pair for t in ts}):
            row = dict(product=p, dimension=key, group=value)
            for k, ts in zip(TICKS, pair):
                pnl = [
                    D(x["扣费损益"])
                    for x in ts
                    if x[key] == value and x["状态"] == "CLOSED"
                ]
                row.update(
                    {
                        f"closed{k}": len(pnl),
                        f"net{k}": sum(pnl),
                        f"ex_max{k}": sum(pnl) - max([0] + pnl),
                    }
                )
            result.append(row)
    return result


def describe(env, key):
    rows = [r for r in env if r["dimension"] == key and r["group"] != "预热不足"]
    good = [
        r["group"]
        for r in rows
        if all(r[f"closed{k}"] >= 20 and r[f"ex_max{k}"] > 0 for k in TICKS)
    ]
    return "、".join(good) or (
        "样本不足"
        if not any(min(r["closed1"], r["closed2"]) >= 20 for r in rows)
        else "未通过"
    )


def verdict(pair, oos):
    if any(D(r["最低可用"]) < 0 for r in pair):
        return "暂缓", "出现负可用"
    nets = [D(r["净利"]) for r in pair]
    if min(nets) <= 0:
        return "暂缓", "成本敏感" if max(nets) > 0 else "双档非正"
    gaps = []
    if any(int(r["已平"]) < 30 for r in pair):
        gaps.append("已平不足30笔")
    for c in ("去最大盈利", "前半净利", "后半净利"):
        if any(D(r[c]) <= 0 for r in pair):
            gaps.append(c + "不为正")
    if gaps:
        return "观察", "、".join(gaps)
    if oos == "本次不支持":
        return "暂缓", "2021 历史留出不支持"
    return "优先复验", "主窗双档通过初筛，" + (oos or "仍需独立验证")


def improvements(data, p, window):
    def better(g, k):
        base = data[p, window, "A", k]
        alt = data[p, window, g, k]
        check(all(base[c] == alt[c] for c in ("首日", "末日", "天数")), "跨窗比较")
        return D(alt["净利"]) > D(base["净利"]) and D(alt["最大回撤百分比"]) < D(
            base["最大回撤百分比"]
        )

    return "".join(g for g in VERSIONS[1:] if all(better(g, k) for k in TICKS))


def historical(products, main):
    six = unique(read(SIX / "账户核验.csv"), "品种", "区间", "版本", "单边跳")
    four = unique(read(OOS / "账户.csv"), "品种", "单边跳")
    conclusions = unique(read(OOS / "汇总.csv"), "品种")
    names = unique(read(SIX / "43品种速查.csv"), "品种")
    paths = {
        "主样本": "main",
        "早期留出": "oos/accounts",
        "补充留出": "extra/accounts",
        "已见复盘": "seen/accounts",
    }
    check(
        len(six) == 996 and len(four) == 8 and len(conclusions) == 4, "外部审计表缺项"
    )
    for (p, w, g, k), r in six.items():
        check(p in products and g in set(VERSIONS) and k in TICKS, "外部未知账户")
        if w != "补充留出":
            original(r, SIX / paths[w])
    for r in four.values():
        original(r, OOS)
    rows = []
    info = {}
    for p in products:
        improved = improvements(six, p, "主样本")
        check((improved or "—") == names[p,]["主样本双改善"], "主窗改善名单不符")
        item = dict(
            name=names[p,]["名称"],
            holdout=[],
            oos="",
            exit_main=improved,
            exit_repeat="",
        )
        info[p] = item
        for k, m in zip(TICKS, main[p]):
            base = six[p, "主样本", "A", k]
            check(
                round(D(base["净利"]), 2) == D(m["净利"])
                and all(
                    m[c] == base[c] for c in ("首日", "末日", "天数", "已平", "未平")
                ),
                "跨实验基准不符 " + p,
            )
        for w in ("早期留出", "补充留出", "已见复盘"):
            if (p, w, "A", "1") not in six:
                continue
            a, b = [six[p, w, "A", k] for k in TICKS]
            better = improvements(six, p, w)
            common = "".join(g for g in improved if g in better)
            item["exit_repeat"] += "".join(
                g
                for g in common
                if all(
                    D(six[p, window, g, k]["净利"]) > 0
                    for k in TICKS
                    for window in ("主样本", w)
                )
            )
            note = "短窗复核" if w == "早期留出" else "仅引用"
            if w == "已见复盘":
                for k, r in zip(TICKS, (a, b)):
                    other = four[p, k]
                    check(
                        round(D(r["净利"]), 2) == D(other["净利"])
                        and r["天数"] == other["日结"]
                        and r["已平"] == other["已平"]
                        and D(other["净利"])
                        == D(conclusions[p,]["一跳净利" if k == "1" else "两跳净利"]),
                        "2021 重合结果不符",
                    )
                note = item["oos"] = conclusions[p,]["结论"]
            item["holdout"].append(
                a["首日"][:4]
                + " "
                + note
                + (" 双正" if min(D(a["净利"]), D(b["净利"])) > 0 else " 未双正")
            )
            rows.append(
                dict(
                    product=p,
                    window=w,
                    start=a["首日"],
                    end=a["末日"],
                    days=a["天数"],
                    net1=a["净利"],
                    net2=b["净利"],
                    closed2=b["已平"],
                    note=note,
                    exit_better=better,
                    exit_better_both=common,
                    run1=a["RunID"],
                    run2=b["RunID"],
                    oos1=four.get((p, "1"), {}).get("RunID", "")
                    if w == "已见复盘"
                    else "",
                    oos2=four.get((p, "2"), {}).get("RunID", "")
                    if w == "已见复盘"
                    else "",
                )
            )
        item["holdout"] = " / ".join(item["holdout"]) or "缺独立窗口"
    check(
        len(rows) == 40 and sum(bool(v["oos"]) for v in info.values()) == 4,
        "留出窗口缺项",
    )
    return rows, info


def entry_cross(products, audited, folder):
    """Reuse the originating study's screens only when every main pair agrees."""
    path = folder / "跨窗速查.csv"
    if not audited or not path.exists():
        return {}
    rows = unique(read(path), "品种", "组")
    expected = {(p, g) for p in products for g in VERSIONS[1:]}
    if set(rows) != expected:
        return {}
    for (p, g), row in rows.items():
        for k in TICKS:
            base, alternative = audited[p, "A", k], audited[p, g, k]
            prefix = f"主{k}跳"
            check(
                D(row[prefix + "原净利"]) == D(base["净利"])
                and D(row[prefix + "新净利"]) == D(alternative["净利"])
                and D(row[prefix + "回撤降幅"])
                == D(base["最大回撤百分比"]) - D(alternative["最大回撤百分比"])
                and D(row[prefix + "平仓"]) == D(alternative["平仓"])
                and D(row[prefix + "负可用日"])
                == max(D(base["负可用日"]), D(alternative["负可用日"])),
                "15m 跨窗表与账户不一致",
            )
    return rows


def entry_status(products, main, folder=ENTRY):
    """尚未收齐全组时只显示 SHA 核对进度。"""
    rows = []
    cards = {}
    for p in products:
        for g in VERSIONS:
            for k in TICKS:
                path = folder / "main" / f"{p.lower()}-{g}-{k}.json"
                if not path.exists():
                    continue
                try:
                    card = json.loads(path.read_bytes())
                except json.JSONDecodeError:
                    continue
                if card["status"] != "COMPLETED":
                    continue
                check(
                    (card["product"], card["risk"], str(card["ticks"]))
                    == (p.lower(), g, k),
                    "15m 身份不符",
                )
                original(
                    dict(
                        原件=card["artifact"],
                        RunID=card["run_id"],
                        SHA256=card["sha256"],
                    ),
                    folder / "main",
                )
                cards[p, g, k] = card
    audited = {}
    source = folder / "账户.csv"
    if len(cards) == len(products) * 12 and source.exists():
        audited = unique(read(source), "品种", "组", "单边跳")
        if len(audited) != len(cards):
            audited = {}
    if audited:
        for key, r in audited.items():
            p, g, k = key
            card = cards[key]
            base = main[p][int(k) - 1]
            check(
                r["RunID"] == card["run_id"]
                and r["SHA256"] == card["sha256"]
                and D(r["净利"]) == D(card["net_pnl"])
                and r["首日"] == base["首日"]
                and r["末日"] == base["末日"],
                "15m 审计表不符",
            )
            if g == "A":
                check(round(D(r["净利"]), 2) == D(base["净利"]), "15m 原版不一致")
    cross = entry_cross(products, audited, folder)
    for p in products:
        versions = []
        if audited:
            for g in VERSIONS[1:]:
                if all(
                    D(audited[p, g, k]["净利"]) > D(audited[p, "A", k]["净利"])
                    and D(audited[p, g, k]["最大回撤百分比"])
                    < D(audited[p, "A", k]["最大回撤百分比"])
                    for k in TICKS
                ):
                    versions.append(g)
        screened = [
            g for g in VERSIONS[1:] if cross and cross[p, g]["稳健初筛"] == "通过"
        ]
        check(set(screened) <= set(versions), "15m 稳健初筛与主窗不一致")
        rows.append(
            dict(
                product=p,
                verified=sum(key[0] == p for key in cards),
                expected=12,
                status="主窗全量可复核" if audited else "待全量审计",
                improved="".join(versions),
                history=(
                    "、".join(g + " 组" + cross[p, g]["历史复查"] for g in screened)
                    or "无组别通过主窗稳健初筛"
                )
                if cross
                else "跨窗表待核对",
            )
        )
    return rows


def build():
    products = sorted(
        x.upper()
        for x in (ROOT / "data/universe/active_products.txt").read_text().split()
    )
    check(len(set(products)) == len(products) == 43, "43 品种清单不符")
    rows = unique(read(MAIN / "账户.csv"), "代码", "窗口", "单边跳")
    trades = defaultdict(list)
    for t in read(MAIN / "逐笔.csv"):
        trades[t["代码"], t["窗口"], t["单边跳"]].append(t)
    check(len(rows) == 88 and set(rows) == set(trades), "账户覆盖不符")
    main = {
        p: [rows[p, "最长" if p == "PS" else "三年", k] for k in TICKS]
        for p in products
    }
    runs = {key: account(row, trades[key]) for key, row in rows.items()}
    print("原版账户核验", len(runs), flush=True)
    hold, info = historical(products, main)
    print("历史复核", len(hold), flush=True)
    entry = entry_status(products, main)
    coverage = unique(
        read(OUT / "sprint8/coverage/matrix.csv"), "strategy", "product", "ticks"
    )
    fit = []
    env = []
    folds = []
    for p, e in zip(products, entry):
        item = info[p]
        a, b = main[p]
        pair = [trades[p, a["窗口"], k] for k in TICKS]
        r, s = [runs[p, a["窗口"], k] for k in TICKS]
        check(r["source"] == s["source"] and r["dates"] == s["dates"], "两档输入不同")
        check(
            (a["首日"], a["末日"], a["天数"])
            == (
                "2025-01-07" if p == "PS" else "2023-12-04",
                "2026-12-02",
                "461" if p == "PS" else "726",
            ),
            "主窗错误",
        )
        summary = environment(p, pair)
        env.extend(summary)
        wf = list(rolling(p, r["dates"], [r["equity"], s["equity"]]))
        folds.extend(wf)
        lots = sorted({int(t["数量"]) for ts in pair for t in ts})
        flags = []
        if p in ("A", "EB", "EG", "JD"):
            flags.append("日限额证据有限")
        if p in ("IC", "IM"):
            flags.append("股指隔离研究")
        if p == "PS":
            flags.append("非同期")
        if len(lots) > 1:
            flags.append("最低手数变化")
            single = [
                x for x in summary if x["dimension"] == "数量" and x["group"] == "1"
            ]
            if single and D(b["净利"]) > 0 and single[0]["net2"] <= 0:
                flags.append("两跳一手已平非正")
        if "短窗复核 未双正" in item["holdout"]:
            flags.append("59日短窗未双正")
        if max(r["margin"], s["margin"]) > 60000:
            flags.append("日结保证金曾超6万")
        if r["fills"] != s["fills"]:
            flags.append("成交路径不同")
        if item["holdout"] == "缺独立窗口":
            flags.append(item["holdout"])
        if D(b["收益率_pct"]) <= D(b["最大回撤_pct"]):
            flags.append("两跳收益率未超回撤")
        status, why = verdict((a, b), item["oos"])
        record = dict(
            product=p,
            name=item["name"],
            period="60m",
            direction=describe(summary, "方向"),
            regime=describe(summary, "行情") + " / " + describe(summary, "波动"),
            lots="、".join(map(str, lots)),
            peak_margin=round(max(r["margin"], s["margin"]), 2),
            net1=a["净利"],
            net2=b["净利"],
            dd2=b["最大回撤_pct"],
            closed2=b["已平"],
            worst2=b["最大单亏"],
            verdict=status,
            reason=why,
            holdout=item["holdout"],
            entry15=e["status"],
            flags="、".join(flags),
            run1=a["RunID"],
            run2=b["RunID"],
            start=a["首日"],
            end=a["末日"],
            days=a["天数"],
            capital=CAPITAL,
            fee2=b["手续费"],
            report2=b["申报费"],
            slippage2=b["滑点"],
            min_cash2=b["最低可用"],
            open2=b["未平"],
            winners_after_train=sum(
                f["train_positive"] * f["test_positive"] for f in wf
            ),
            positive_train=sum(f["train_positive"] for f in wf),
            folds=len(wf),
            exit_improved=item["exit_main"],
            exit_repeat_positive=item["exit_repeat"],
            entry_improved=e["improved"],
            entry_history=e["history"],
        )
        for strategy in ("subing", "donchian"):
            for k in TICKS:
                c = coverage[strategy, p, k]
                record[strategy + k] = (
                    c["net"] if c["current"] == "COMPLETED" else c["reason"]
                )
        fit.append(record)
    ps = [rows["PS", "近一年", k] for k in TICKS]
    return {
        "fit": fit,
        "holdout": hold,
        "environment": env,
        "rolling": folds,
        "entry15": entry,
    }, ps


def save(tables, ps):
    fit = tables["fit"]
    folds = [r for r in tables["rolling"] if r["product"] != "PS"]
    trained = [r for r in folds if r["train_positive"]]
    stats = Counter(r["verdict"] for r in fit)
    accepted = "、".join(r["product"] for r in fit if r["verdict"] == "优先复验")
    count = sum(r["verified"] for r in tables["entry15"])
    single_loss = "、".join(
        r["product"] for r in fit if "两跳一手已平非正" in r["flags"]
    )
    early = "、".join(
        r["product"]
        for r in fit
        if r["verdict"] == "优先复验" and "59日短窗未双正" in r["flags"]
    )
    report = f"""# 第九批 A 线 · 火天大有原版适配诊断

[43 品种](fit.csv) 中，优先复验 {stats["优先复验"]} 个（{accepted}），观察 {stats["观察"]} 个，暂缓 {stats["暂缓"]} 个。沿用已有初筛，要求两档均盈利、各平仓至少 30 笔、去最大盈利和前后半窗均正。负可用或 2021 专项不支持则暂缓。此处只安排研究顺序，不晋升、不调整五组模拟账户。主窗已见。

- 42 个三年窗从 2023-12-04 至 2026-12-02 共 726 日。PS 从 2025-01-07 起 461 日单列。PS 近一年重叠窗双档净利 {ps[0]["净利"]} / {ps[1]["净利"]} 元，不计作留出。
- 每户 100 万元，原版双向 60 分钟 32 根已完成线末端，收线后 2 秒，实月成交。1/2 为单边跳数。净利含未平盯市与申报费，dd2 为日结最大回撤百分数。lots 为历史最低合规手数的成交取值，peak_margin 为双档日结保证金峰值元。6 万标记仅对照 20 万的 30%，无法推断开仓时准入。成交路径变化时两档差额含交易变化。
- [方向与环境](environment.csv) 按已平交易诊断，双档均至少 20 笔且各自去最大盈利后仍正才显示分组。用同实月入场前完成线的 ER20 绝对值不低于 0.4 判趋势，20 根均绝对收益超过此前 60 个均值的中位数判高波动。预热不足单列。分组未分摊申报费，不能证明单方向、单因子或过滤策略有效。
- 优先复验中，{early} 在 2019 年 11 月至 2020 年 1 月的 59 日短窗未能双档盈利。2021 年 185 日专项较强支持 ZN，部分支持 PK，不支持 OI、UR。{single_loss} 两跳账户整体为正，但一手已平交易合计非正，需核查多手交易集中度。
- [滚动诊断](rolling.csv) 以同户权益差计算。前 242 日双档为正的窗口中，后续 121 日仍双正的有 {sum(r["test_positive"] for r in trained)}/{len(trained)}，全部同期后窗双正 {sum(r["test_positive"] for r in folds)}/{len(folds)}。PS 单列，不足 121 日的尾段不用。历史已见且训练有重叠，未重新开仓或独立做盲验。
- [留出](holdout.csv) 复用早期 33 个短窗，2022 年 3 个仅引用。2021 年 4 个已见复盘和四品种专项逐户对齐，仅计一次。两窗双档均净利升、回撤降且均盈利的退出版本涉及 {sum(bool(r["exit_repeat_positive"]) for r in fit)} 个品种。退出 B 至 F 的定义见[六组研究](../../htdy-six43-20261219/结论.md)。
- [15 分钟入场](entry15.csv) 主样本已核对 {count}/516 份原件摘要。{tables["entry15"][0]["status"]}。全量账户审计表齐备后才展示两档均净利升、回撤降的版本，字母仅对应[入场研究](../../htdy-entry15-20261219/研究约定.md)。刷新执行 services/quant-api/.venv/bin/python scripts/run_research.py scripts/research/s9a_fit.py。
- [第八批覆盖表](../../sprint8/coverage/matrix.csv) 的苏冰与唐奇安各档单列净额或阻断码，窗口及执行合同不同，不作横向收益排名。原版 [88 份账户索引](../../htdy43-complete-20261218/账户.csv)、[六组对照](../../htdy-six43-20261219/账户核验.csv)、[四品种专项](../../htdy4-oos-20261219/账户.csv) 可按 RunID 追溯。
"""
    TARGET.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=TARGET) as temp:
        for name, rows in tables.items():
            path = Path(temp) / (name + ".csv")
            with path.open("w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=rows[0])
                writer.writeheader()
                writer.writerows(rows)
            check(len(read(path)) == len(rows), "写回行数不符")
        (Path(temp) / "结论.md").write_text(report, encoding="utf-8")
        for path in Path(temp).iterdir():
            path.replace(TARGET / path.name)
    print(stats, accepted, count)


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 45
        save(*build())
