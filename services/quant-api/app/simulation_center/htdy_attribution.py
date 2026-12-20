"""Describe verified differences without inventing fills or revaluing either account."""
from collections import defaultdict
from decimal import Decimal as D

from app.backtest_center.native_products import GUIDED_PRODUCTS
from guiyi_quant.htdy_paper import product
from .htdy_forward_store import stamp

REASONS = {
    "FREE_CASH": "可用资金不足，模拟拒绝开仓",
    "ESTIMATED_MARGIN_LIMIT": "预计保证金超过 40% 上限，模拟拒绝开仓",
    "NO_STACK": "模拟账户已有同向持仓，不重复开仓",
    "PENDING": "模拟账户已有待执行委托",
    "NO_CANDIDATE_TODAY": "当日没有下一可执行分钟，模拟顺延",
    "MISSED_INTENT": "模拟端错过了生成意图的时间窗口",
    "MISSED_ORDER_WINDOW": "模拟端错过了提交委托的时间窗口",
    "ROLL_BARRIER": "旧合约换月尚未完成，模拟端暂停新合约交易",
    "NO_RECENT_ENTRY_QUOTE": "模拟端缺少及时的开仓报价",
    "PAPER_TERMS_MISSING": "模拟端缺少交易参数",
    "FORWARD_LATE_RECEIPT": "模拟端收到完成线时已超时",
    "PAPER_WINDOW_UNPROVEN": "模拟端无法验证信号计算窗口",
}
DIRECTION = {"buy": "买", "sell": "卖", "blocked": "受阻", "none": "无信号"}


def _groups(rows, key):
    grouped = defaultdict(list)
    for row in rows:
        grouped[key(row)].append(row)
    return grouped


def _pairs(diff, key):
    left = _groups(diff["paper_only"], key)
    right = _groups(diff["native_only"], key)
    for k in sorted(left.keys() | right.keys(), key=str):
        yield k, left[k], right[k]


def _signal_findings(diff, trace, add):
    for (at, symbol), a, b in _pairs(diff, lambda x: (x[0], x[1][:2].upper())):
        contract = (b or a)[0][1]
        if len(a) == 1 and a[0][2] == "blocked":
            reason = trace.get((at, symbol), {}).get("status", "").removeprefix("BLOCKED:")
            add("信号受阻", REASONS.get(reason, "模拟端未能完成该端点的信号计算"), at, contract,
                reason not in REASONS)
        elif len(a) == len(b) == 1 and a[0][1] != b[0][1]:
            add("实月不同", f"模拟使用 {a[0][1]}，回测使用 {b[0][1]}，需核对主力切换时点", at, contract, True)
        elif len(a) == len(b) == 1:
            add("信号不同", f"模拟为{DIRECTION[a[0][2]]}，回测为{DIRECTION[b[0][2]]}。需核对两端 32 根完成线与确认时刻",
                at, contract, True)
        else:
            side = "模拟" if not b else "回测" if not a else "两端"
            add("信号端点未配对", f"{side}有未配对的观测，需核对时段、收线及覆盖范围", at, contract, True)


def _fill_findings(diff, trace, triggers, add):
    price = D(0)
    for (at, contract), a, b in _pairs(diff, lambda x: (x[0], x[1])):
        if len(a) == len(b) == 1:
            x, y = a[0], b[0]
            if x[2:4] != y[2:4]:
                add("开平或手数不同", f"模拟 {x[2]} {x[3]} 手，回测 {y[2]} {y[3]} 手。需核对原持仓、手数限制和可用资金",
                    at, contract, True)
                continue
            if D(x[4]) != D(y[4]):
                impact = (D(y[4]) - D(x[4])) * x[3] * GUIDED_PRODUCTS[product(contract)].multiplier
                price += impact
                add("成交价格不同", f"同一分钟同向同量，模拟价 {x[4]}，回测价 {y[4]}，价差影响 {impact:+f} 元",
                    at, contract)
            for index, title in ((5, "手续费"), (6, "滑点")):
                if D(x[index]) != D(y[index]):
                    add(title + "不同", f"同笔模拟扣除 {x[index]} 元，回测扣除 {y[index]} 元", at, contract)
            continue
        if not a and len(b) == 1:
            origins = triggers.get((at, contract), [])
            if len(origins) == 1:
                trigger, role = origins[0]
                evidence = trace.get((trigger, contract[:2]), {})
                direction = "buy" if b[0][3] > 0 else "sell"
                if evidence.get("contract") == contract and evidence.get("direction") == direction:
                    if role == "SIGNAL_OPEN" and evidence.get("unfilled"):
                        source, bar, quantity = evidence["unfilled"]
                        if (source == evidence.get("source") and stamp(bar.bar_end) == at
                                and bar.contract == contract and quantity == b[0][3]):
                            if not bar.session_open:
                                detail = "模拟端该分钟不在可成交时段"
                            elif bar.volume < abs(quantity):
                                detail = f"模拟端该分钟成交量 {bar.volume} 手，不足以整单成交 {abs(quantity)} 手"
                            elif quantity > 0 and bar.open >= bar.limit_up:
                                detail = "模拟端实月开盘触及涨停，无法买入"
                            elif quantity < 0 and bar.open <= bar.limit_down:
                                detail = "模拟端实月开盘触及跌停，无法卖出"
                            else:
                                detail = None
                            if detail:
                                add("模拟委托未成交", detail, at, contract)
                                continue
                    decision = evidence.get("status", "").removeprefix("BLOCKED:")
                    plans = [(act, reason) for act, reason, src in evidence.get("plans", [])
                             if src == evidence.get("source")]
                    codes = {reason for action, reason in plans if action in ("REJECT", "HOLD")}
                    if not plans and decision in REASONS:
                        codes.add(decision)
                    if role == "SIGNAL_OPEN" and len(plans) <= 1 and len(codes) == 1 and next(iter(codes)) in REASONS:
                        code = next(iter(codes))
                        add("模拟未开仓", f"{REASONS[code]}（{code}）。同合约同信号端点对应的回测开仓已成交",
                            trigger, contract)
                        continue
        side = "模拟" if not b else "回测" if not a else "双方"
        add("成交未配对", f"{side}存在未配对成交。需核对信号来源、委托时序、限价和分钟成交量",
            at, contract, True)
    return price


def explain(diffs, delta, paper, native, trace):
    findings = []

    def add(title, detail, at=None, contract=None, pending=False):
        findings.append(dict(title=title, detail=detail, at=at, contract=contract, pending=pending))

    _signal_findings(diffs["signals"], trace, add)
    triggers = defaultdict(list)
    for at, contract, trigger, role in native.get("triggers", []):
        triggers[at, contract].append((trigger, role))
    price = _fill_findings(diffs["fills"], trace, triggers, add)
    for contract, a, b in _pairs(diffs["positions"], lambda x: x[0]):
        if len(a) == len(b) == 1 and a[0][1] == b[0][1]:
            add("结算成本不同", f"同量持仓，模拟成本 {a[0][2]}，回测成本 {b[0][2]}。需核对实月结算价",
                contract=contract, pending=True)
        else:
            add("收盘仓位不同", "需核对上日结转、当日开平和换月记录", contract=contract, pending=True)
    if D(delta["margin"]):
        add("保证金不同", f"模拟减回测为 {delta['margin']} 元。核对持仓、结算价及保证金率，保证金不计入损益",
            pending=True)

    def cost(index):
        return sum((D(x[index]) for x in native["fills"]), D(0)) - sum((D(x[index]) for x in paper["fills"]), D(0))

    fee, slip = cost(5), cost(6)
    carry = D(delta["net"]) - D(delta["pnl"])
    rest = D(delta["pnl"]) - fee - slip - price
    if rest:
        add("当日损益待拆分", f"扣除费用差额和可配对价差后，还剩 {rest:+f} 元。需核对未配对成交、上日持仓与结算依据",
            pending=True)
    if carry:
        add("前期差额结转", f"期初已有 {carry:+f} 元差额，未计入当日新增差额")
    findings.sort(key=lambda f: (f["at"] is None, f["at"] or "", f["contract"] or ""))
    return dict(findings=findings, pending=any(f["pending"] for f in findings),
                carry=str(carry), commission=str(fee), slippage=str(slip), price=str(price), residual=str(rest))
