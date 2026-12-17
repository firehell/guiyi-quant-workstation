"""Validate the run identity, PIT signal, native fill and physical round trip before aggregation."""

from collections import Counter
import csv
from datetime import datetime, date, timedelta
from decimal import Decimal as D
import gzip
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import sys
from app.backtest_center.codec import digest
from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.native_products import GUIDED_PRODUCTS, CFFEX_INDEX_PRODUCTS
from app.market_data.operational_universe import load_operational_products
from lxj_model import NAMES, admissible

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / "output" / "lxj-original" / "1y"
MODEL = sha256(Path(__file__).with_name("lxj_model.py").read_bytes()).hexdigest()
RUNNER = sha256(Path(__file__).with_name("lxj_native.py").read_bytes()).hexdigest()
SCOPE = sorted(set(load_operational_products()) - CFFEX_INDEX_PRODUCTS)
CAPITAL = D(1000000)
DT = datetime.fromisoformat


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def read(path):
    with gzip.open(path) as f:
        return json.load(f)


def ratio(x, y, scale=1):
    return (D(x) * scale / D(y)).quantize(D("0.0001")) if y else None


def write(dest, rows):
    with dest.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(
            f, fieldnames=list(dict.fromkeys(k for r in rows for k in r))
        )
        writer.writeheader()
        writer.writerows(rows)


def verify(path, src, signals):
    x = read(path)
    s = x["snapshot"]
    if s["runner"] != RUNNER or s["model"] != MODEL:
        return
    uid = x["run_id"]
    p, k, t = s["product"], s["formula"], s["slippage"]
    label = f"{p}-{k}-{t}-{uid}.gz"
    r = x["result"]
    require(path.name == label and uid == digest(s) and digest(r) == x["sha"], "HASH")
    require(
        s["start"] == "2025-12-03"
        and s["end"] == "2026-12-02"
        and s["input_sha256"] == src["input_sha256"]
        and D(s["capital"]) == CAPITAL
        and src["native"] == [item[:2] for item in s["native"]]
        and src["stats"] == s["counts"],
        "INPUT",
    )
    require(not src["errors"], "TERMS")
    report = r.get("report", r)
    attempts = {a["signal_id"]: a for a in report["attempts"]}
    require(len(attempts) == len(report["attempts"]), "ATTEMPT_DUPLICATE")
    for a in attempts.values():
        if a["role"] == "SIGNAL_OPEN" and a["orders"]:
            require(
                signals[k, a["contract"], a["signal_bar_end"]]
                == [a["side"], a["branch"], a["reference"], a["stop"], a["target"]],
                "SIGNAL",
            )
    fills = report["fills"] if "error" in r else report["native_fills"]
    byid = {}
    slip = D(0)
    for fill in fills:
        key = fill["native_trade_id"]
        a = attempts[fill["signal_id"]]
        require(
            key not in byid
            and DT(a["signal_bar_end"]) + timedelta(seconds=2)
            == DT(fill["signal_available_at"])
            < DT(fill["modeled_fill_at"])
            < DT(fill["native_fill_at"]),
            "CLOCK",
        )
        require(src["owners"][fill["trading_day"]] == fill["contract"], "FILL_OWNER")
        byid[key] = fill
        diff = (D(fill["price"]) - D(fill["reference_open"])) * (
            1 if fill["side"] == "BUY" else -1
        )
        require(
            diff == t * execution_tick(p, date.fromisoformat(fill["trading_day"])),
            "SLIPPAGE",
        )
        slip += diff * fill["quantity"] * GUIDED_PRODUCTS[p].multiplier
    base = dict(
        账户ID=uid,
        开仓申请=sum(a["role"] == "SIGNAL_OPEN" for a in attempts.values()),
        成交回报=len(fills),
    )
    if "error" in r:
        return dict(
            base,
            状态="中断",
            原因=r["error"],
            最后退出触发=report["attempts"][-1]["role"] if attempts else "",
            最后退出尝试数=len(report["attempts"][-1]["orders"]) if attempts else 0,
            完成结算日=len(r["settlements"]),
            最后持仓合约=fills[-1]["contract"] if fills else "",
            中断前最后报单=report["attempts"][-1]["orders"][-1]["candidate_open_at"]
            if attempts and report["attempts"][-1]["orders"]
            else "",
        ), []
    eq = r["equity"]
    require(
        [e["trading_day"] for e in eq]
        == src["days"]
        == report["evaluation_trading_days"]
        and len(eq) == 242
        and report["terminal_position"] is None
        and len(report["native_settlements"]) >= 242
        and len(fills) == 2 * len(r["trades"]),
        "INCOMPLETE",
    )
    pnls = []
    fees = D(0)
    detail = []
    exits = Counter()
    multi = lost_rr = 0
    seen = set()
    for trade in r["trades"]:
        i, j = trade["native_entry_id"], trade["native_exit_id"]
        entry, close = byid[i], byid[j]
        plan = attempts[trade["entry_signal_id"]]
        side = plan["side"]
        qty = trade["quantity"]
        require(
            i not in seen
            and j not in seen
            and trade["status"] == "CLOSED"
            and entry["trading_day"] == close["trading_day"]
            and entry["contract"] == close["contract"] == trade["contract"]
            and entry["quantity"] == close["quantity"] == qty
            and entry["position_effect"] == "OPEN"
            and close["position_effect"] == "CLOSE_TODAY"
            and entry["side"] != close["side"]
            and entry["signal_id"] == trade["entry_signal_id"]
            and close["signal_id"] == trade["exit_signal_id"]
            and DT(entry["native_fill_at"]) < DT(close["modeled_fill_at"]),
            "PAIR",
        )
        seen.update((i, j))
        gross = (
            side
            * (D(close["price"]) - D(entry["price"]))
            * qty
            * GUIDED_PRODUCTS[p].multiplier
        )
        fee = D(entry["fee"]) + D(close["fee"])
        pnl = D(trade["net_pnl"])
        require(
            abs(gross - fee - pnl) <= D(".000001")
            and abs(fee - D(trade["fees"])) <= D(".000001"),
            "TRADE",
        )
        pnls.append(pnl)
        fees += fee
        exits[close["role"]] += 1
        multi += qty > 1
        valid = admissible(side, D(entry["price"]), D(plan["stop"]), D(plan["target"]))
        lost_rr += not valid
        detail.append(
            dict(
                代码=p.upper(),
                策略=k,
                每边跳数=t,
                交易日=entry["trading_day"],
                实月=entry["contract"],
                方向=trade["direction"],
                手数=qty,
                分支=plan["branch"],
                信号收盘=plan["signal_bar_end"],
                信号价=plan["reference"],
                预设止损=plan["stop"],
                首目标=plan["target"],
                成交时仍达二比一=valid,
                入场=trade["entry_at"],
                入场价=trade["entry_price"],
                出场=trade["exit_at"],
                出场价=trade["exit_price"],
                出场原因=close["role"],
                手续费=trade["fees"],
                净盈亏=pnl,
                账户ID=uid,
                入场ID=i,
                出场ID=j,
            )
        )
    net = sum(pnls, D(0))
    require(abs(net - (D(eq[-1]["equity"]) - CAPITAL)) < D(".01"), "EQUITY")
    wins = sum(x for x in pnls if x > 0)
    losses = -sum(x for x in pnls if x < 0)
    high = CAPITAL
    dd = D(0)
    for e in eq:
        high = max(high, D(e["equity"]))
        dd = max(dd, (high - D(e["equity"])) / high)
    n = len(pnls)
    return dict(
        base,
        状态="完成" if n else "无成交",
        原因="",
        完成结算日=len(eq),
        笔数=n,
        多手笔数=multi,
        盈利笔数=sum(v > 0 for v in pnls),
        盈利合计=wins,
        亏损绝对值=losses,
        净盈亏=net,
        回报百分比=ratio(net, CAPITAL, 100),
        日结最大回撤百分比=ratio(dd, 1, 100),
        胜率百分比=ratio(sum(v > 0 for v in pnls), n, 100),
        利润因子=ratio(wins, losses),
        单笔净额=ratio(net, n),
        手续费=fees,
        成交滑点折额=slip,
        成交后不足二比一=lost_rr,
        止损=exits["STOP"],
        首目标=exits["TARGET"],
        均线退出=exits["MA_EXIT"],
        收盘退出=exits["SESSION_CLOSE"],
    ), detail


def summary(rows):
    group = [r for r in rows if r["状态"] in ("完成", "无成交")]

    def total(k):
        return sum((r[k] for r in group), D(0))

    n = total("笔数")
    net = total("净盈亏")
    return dict(
        完成含无成交=len(group),
        有成交=sum(r["笔数"] > 0 for r in group),
        盈利=sum(r["净盈亏"] > 0 for r in group),
        亏损=sum(r["净盈亏"] < 0 for r in group),
        中断=sum(r["状态"] == "中断" for r in rows),
        规则缺失=sum(r["状态"] == "缺报单依据" for r in rows),
        笔数=n,
        胜率百分比=ratio(total("盈利笔数"), n, 100),
        利润因子=ratio(total("盈利合计"), total("亏损绝对值")),
        独立净额合计=net,
        单笔净额=ratio(net, n),
        手续费=total("手续费"),
        成交滑点折额=total("成交滑点折额"),
        多手笔数=total("多手笔数"),
        成交后不足二比一百分比=ratio(total("成交后不足二比一"), n, 100),
        止损=total("止损"),
        首目标=total("首目标"),
        均线退出=total("均线退出"),
        收盘退出=total("收盘退出"),
    )


def fmt(n, d=0):
    return "—" if n is None else f"{n:,.{d}f}"


def render(dest, groups, rows):
    page = [
        """<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>雷行健 · 九策略日内回测</title><style>
body{font:15px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif;background:#f4f5f4;color:#182e33;margin:0}
main{max-width:1220px;margin:auto;padding:32px 3%}h1{font-size:clamp(26px,4vw,42px);margin:8px 0}h2{font-size:21px;margin:32px 0 7px}
small,p{color:#506268}section{background:white;border-radius:12px;overflow:auto;margin:14px 0;border:1px solid #dbe3e1}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums;white-space:nowrap}
th,td{text-align:right;padding:10px 12px;border-bottom:1px solid #e9eeed}th{background:#e5eeea;color:#3d5755;font-weight:600;font-size:13px}
td:first-child,th:first-child{text-align:left;position:sticky;left:0;background:white;z-index:1}td.plus{color:#a53926;background:#fff1ed}td.minus{color:#006757;background:#ecf7f1}
button{font:inherit;cursor:pointer;background:white;border:1px solid #b3c5c1;border-radius:9px;padding:7px 20px;color:#284640}button[aria-pressed=true]{color:white;background:#174941}
nav{position:sticky;top:0;background:#f4f5f4;padding:10px 0;z-index:3}a{color:#126055;margin-right:18px}strong{font-size:20px}
.muted{color:#738082;background:#f8f9f9}.warn{background:#fff4db;color:#8d5818}.cells{max-height:72vh}.cells th{position:sticky;top:0;z-index:2}.cells th:first-child{z-index:3}
.cells td{font-size:14px;line-height:1.45}td small{display:block;font-size:11px}tr:hover td{box-shadow:inset 0 0 0 99px #33665408}
</style><main><small>归一量化　 /　历史研究　 /　2025.12.03 – 2026.12.02</small><h1>雷行健 · 九策略日内回测</h1>
<p>41 个商品品种，242 个交易日。每套策略、每个品种均单独使用 100 万元初始资金，双向交易，按当日最低合法手数下单。金额单位为元。</p>
<nav><button aria-pressed="true" onclick="show(1)">每边 1 跳</button> <button aria-pressed="false" onclick="show(2)">每边 2 跳</button>　<a href="#rules">口径与限制</a></nav>"""
    ]
    for t in (1, 2):
        view = [r for r in rows if r["每边跳数"] == t]
        z = summary(view)
        active = z["有成交"]
        page.append(f"""<div id="tab{t}" {"hidden" if t == 2 else ""}>
        <section style="padding:22px"><strong>{active} 个有成交的完整账户中，{z["盈利"]} 个盈利，{z["亏损"]} 个亏损</strong>
        <p>369 格中完整结算 {z["完成含无成交"]} 格，含 {z["完成含无成交"] - active} 格无成交。{z["中断"]} 格中断，{z["规则缺失"]} 格缺报单依据。完整账户合计 {fmt(z["笔数"])} 笔，按笔汇总胜率 {fmt(z["胜率百分比"], 2)}%，利润因子 {fmt(z["利润因子"], 2)}。</p>
        不同滑点会改变可成交性。两档各自统计完整账户，不能直接相减作为滑点损失。</section>
        <h2>九套策略 · 每边 {t} 跳</h2>
        <p>独立账户净额相加只用于核对规模，未做共享资金组合。利润因子为盈利交易净额之和除以亏损交易净额绝对值之和。分母为零时留空。</p>
        <section><table><thead><tr><th>策略</th><th>完成</th><th>有成交</th><th>盈利品种</th><th>中断</th><th>笔数</th><th>胜率 %</th><th>利润因子</th><th>净额合计</th><th>单笔净额</th><th>成交后低于 2∶1 %</th></tr></thead><tbody>""")
        for g in groups:
            if g["每边跳数"] != t:
                continue
            page.append(
                f"<tr><td>{g['策略']}　{g['名称']}</td>"
                + "".join(
                    f"<td>{fmt(g[key], dec)}</td>"
                    for key, dec in [
                        ("完成含无成交", 0),
                        ("有成交", 0),
                        ("盈利", 0),
                        ("中断", 0),
                        ("笔数", 0),
                        ("胜率百分比", 2),
                        ("利润因子", 2),
                        ("独立净额合计", 2),
                        ("单笔净额", 2),
                        ("成交后不足二比一百分比", 1),
                    ]
                )
                + "</tr>"
            )
        page.append(
            '</tbody></table></section><h2>41 个品种逐一对照</h2><p>上行显示净盈亏，下行显示笔数。红色为盈利，绿色为亏损。悬停查看胜率、日结最大回撤或中断详情。</p><section class="cells"><table><thead><tr><th>品种</th>'
            + "".join(
                f"<th>{i} {v}</th>"
                for i, v in enumerate(
                    [
                        "关键位",
                        "矩形",
                        "三角形",
                        "VWAP",
                        "均线",
                        "ABC",
                        "日高低",
                        "陷阱",
                        "枢轴",
                    ],
                    1,
                )
            )
            + "</tr></thead><tbody>"
        )
        for p in SCOPE:
            items = [r for r in view if r["代码"] == p.upper()]
            page.append(f"<tr><td>{items[0]['品种']} {p.upper()}</td>")
            for cell in items:
                state = cell["状态"]
                if state == "完成":
                    net = cell["净盈亏"]
                    style = "plus" if net > 0 else "minus" if net < 0 else ""
                    info = f"胜率 {fmt(cell['胜率百分比'], 2)}%　日结最大回撤 {fmt(cell['日结最大回撤百分比'], 3)}%　手续费 {fmt(cell['手续费'], 2)}　多手 {cell['多手笔数']} 笔"
                    content = f"{fmt(net, 2)}<small>{cell['笔数']} 笔</small>"
                else:
                    style = "warn" if state == "中断" else "muted"
                    info = cell["原因"] + " " + cell.get("中断前最后报单", "")
                    content = (
                        state
                        + "<small>"
                        + (
                            str(cell["完成结算日"]) + " 日已结算"
                            if state == "中断"
                            else str(cell["计划信号"]) + " 个信号"
                        )
                        + "</small>"
                    )
                page.append(
                    f'<td class="{style}" title="{escape(info)}">{content}</td>'
                )
            page.append("</tr>")
        page.append("</tbody></table></section></div>")
    page.append("""<h2 id="rules">口径与限制</h2>
<p>九类入场按书中第六章机械化。以分钟量价近似人工判断，未复现美股盘前选股、消息与逐笔盘口。每笔以第一目标整笔退出，不模拟主观分批和再加仓。第九套沿用印刷公式，目标反向不交易。</p>
<p>交易计划在已完成分钟收盘检查毛盈亏比至少 2∶1。确认延迟 2 秒，之后才提交，下一可执行分钟按开盘价和不利滑点撮合。入场偏移可能使原计划不再达标，统计时保留。离场按完成分钟触发，实际退出可迟于触发，不能保证止损价。</p>
<p>日夜盘分别收盘前 10 分钟开始退出。若滑点后价格超出当分钟范围，或缺少对手成交条件，开仓作废，平仓继续尝试。未平则中断，表内不展示残缺年度收益。缺报单依据、无成交和中断分别统计。日结回撤未覆盖盘中风险。本次没有样本外验证。</p>""")
    for name in ("九策略汇总", "品种明细", "完整账户逐笔", "全品种信号", "核对"):
        page.append(f'<a href="{name}.csv">{name} CSV</a>')
    page.append(
        """</main><script>function show(t){[1,2].forEach(i=>{document.getElementById('tab'+i).hidden=i!==t;document.querySelectorAll('button')[i-1].setAttribute('aria-pressed',String(i===t))})}</script></html>"""
    )
    (dest / "雷行健九策略回测.html").write_text("".join(page), encoding="utf8")


def main():
    partial = "--partial" in sys.argv
    require(len(SCOPE) == 41, "UNIVERSE")
    rows = []
    trades = []
    signals = []
    audit = []
    for p in SCOPE:
        path = BASE / "signals" / f"{p}.gz"
        if partial and not path.exists():
            continue
        y = read(path)
        src = y["data"]
        require(
            digest(src) == y["sha"] and src["model"] == MODEL and src["product"] == p,
            "SOURCE",
        )
        selection = json.loads((BASE / "selection" / f"{p}.json").read_bytes())
        calendar = selection["payload"]
        require(
            selection["sha256"] == digest(calendar) == src["input_sha256"],
            "SELECTION_DRIFT",
        )
        owners = {r["trading_day"]: r["contract"] for r in calendar["rank1"]}
        require(sorted(owners) == src["days"] and len(owners) == 242, "DAYS")
        require(
            all(owners[day] == code for _, code, day, *_ in src["plans"]),
            "SIGNAL_OWNER",
        )
        src["owners"] = owners
        sig = {(a, b, d): v for a, b, c, d, *v in src["plans"]}
        require(len(sig) == len(src["plans"]), "DUPLICATE")
        for k, code, day, tm, side, branch, ref, stop, target in src["plans"]:
            signals.append(
                dict(
                    代码=p.upper(),
                    策略=k,
                    交易日=day,
                    合约=code,
                    收盘时刻=tm,
                    方向=side,
                    分支=branch,
                    信号价=ref,
                    保护位=stop,
                    目标=target,
                )
            )
        audit.append(
            dict(
                代码=p.upper(),
                物理合约数=len(src["native"]),
                缺规则合约数=len(src["errors"]),
                缺项=json.dumps(src["errors"]),
                截断重算分钟=src["prefix_minutes"],
                枢轴方向冲突场次=src["stats"].get("pivot_inverted_sessions", 0),
                突破目标无效次数=src["stats"].get("pivot_bad_target", 0),
            )
        )
        for t in (1, 2):
            for k, name in enumerate(NAMES, 1):
                stats = src["stats"]
                base = dict(
                    代码=p.upper(),
                    品种=GUIDED_PRODUCTS[p].label.split(" ·")[0],
                    策略=k,
                    名称=name,
                    每边跳数=t,
                    形态触发=stats.get(f"{k}.raw", 0),
                    缺目标=stats.get(f"{k}.no_target", 0),
                    盈亏比不足=stats.get(f"{k}.rr", 0),
                    计划信号=stats.get(f"{k}.signals", 0),
                )
                valid = [
                    v
                    for f in (BASE / "accounts").glob(f"{p}-{k}-{t}-*.gz")
                    if (v := verify(f, src, sig))
                ]
                if src["errors"]:
                    rows.append(
                        dict(
                            base,
                            状态="缺报单依据",
                            原因=",".join(sorted(set(src["errors"].values()))),
                        )
                    )
                elif partial and not valid:
                    continue
                else:
                    require(len(valid) == 1, f"ACCOUNT_COUNT {p} {k} {t}")
                    result, detail = valid[0]
                    trades.extend(detail)
                    rows.append(dict(base, **result))
        if partial:
            print(p, len(rows), len(trades))
    if partial:
        return
    require(len(rows) == 738, "MATRIX")
    groups = []
    for t in (1, 2):
        for k, name in enumerate(NAMES, 1):
            cells = [r for r in rows if r["策略"] == k and r["每边跳数"] == t]
            groups.append(dict(每边跳数=t, 策略=k, 名称=name, **summary(cells)))
        print(t, summary([r for r in rows if r["每边跳数"] == t]))
    dest = BASE / "report"
    dest.mkdir(exist_ok=True)
    for title, items in [
        ("九策略汇总", groups),
        ("品种明细", rows),
        ("完整账户逐笔", trades),
        ("全品种信号", signals),
        ("核对", audit),
    ]:
        write(dest / (title + ".csv"), items)
    render(dest, groups, rows)


if __name__ == "__main__":
    main()
