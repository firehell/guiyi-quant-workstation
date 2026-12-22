"""Check the submitted answer sheet against the original locked decisions and their physical bars."""
import argparse
from decimal import Decimal as D
from hashlib import sha256
from html import escape
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from app.backtest_center.codec import digest
from scripts.research import subing_breadth_review as form
from scripts.research import subing_dynamic_behavior as entry
from scripts.research import subing_dynamic_holding_review as holding
from scripts.research.subing_direction import direction, entry_view

ANSWER_PIN = "90b5610f3486e7237bc1064b848160e47f17840598f368d682fc56cf47ce56df"
OUTPUT = form.ROOT / "output/subing-breadth-20261222/reviewed"
ANSWERS = OUTPUT / (ANSWER_PIN + ".json")
REPORT = OUTPUT / "index.html"
ACTIONS = dict(OPEN="开仓", OBSERVE="观察", SKIP="放弃", HOLD="继续持有", REDUCE="减仓",
               CLEAR="清仓", ADD="加仓", HANDOVER="交上级管理")
NEAR = dict(NEAR="近", FAR="远", UNPROVEN="未判")
check = form.check


def validate(raw, proofs):
    check(sha256(raw).hexdigest() == ANSWER_PIN, "ANSWER_DIGEST")
    sheet = json.loads(raw)
    check(sheet.keys() == {"format", "summary", *form.CASES}
          and sheet["format"] == "subing-breadth-review-v1" and sheet["summary"] == "", "FORMAT")
    for group, cases in form.CASES.items():
        part = sheet[group]
        check(part.keys() == form.FIELDS | {"answers"} and all(
            part[k] == proofs[group][k] for k in form.FIELDS), "RECEIPT_ID")
        check([a["case"] for a in part["answers"]] == cases, "CASE_ORDER")
        for answer in part["answers"]:
            check(answer["seen"] is False and isinstance(answer["note"], str), "SEEN_OR_NOTE")
            if group == "blind":
                check(answer["action"] in entry.CHOICES and answer["geometry"] in ("NEAR", "FAR"),
                      "ENTRY_ACTION")
            else:
                check(answer["action"] in ACTIONS.keys() - set(entry.CHOICES), "HOLDING_ACTION")
    return sheet


def rebuild(group, proof):
    """Verify original public chart and private forecast before joining any answers."""
    folder = form.ROOT / form.ARCHIVE
    model = entry if group == "blind" else holding
    original = form.public_file(folder / group / "public/index.html", proof["page_sha256"])
    sealed = json.loads(form.public_file(folder / group / "sealed/predictions.json", proof["commitment"]))
    check(digest(sealed) == proof["commitment"] and not sealed["missing_slots"]
          and digest(model.PROTOCOL) == proof["protocol"] == digest(sealed["protocol"]), "PROTOCOL")
    products = [s[1] for s in entry.SLOTS] if group == "blind" else holding.PROTOCOL["slots"]
    records = {}
    for product, prediction in zip(products, sealed["predictions"], strict=True):
        path = folder / "forward" / product / (prediction["run"] + ".json")
        check(path.resolve() == path, "RUN_PATH")
        records[product] = json.loads(path.read_bytes())
    cards, predictions, missing = model.collect_cards(records)
    check(not missing and [c["case"] for c in cards] == form.CASES[group]
          and digest(cards) == sealed["cards_sha256"] and predictions == sealed["predictions"]
          and model._page(cards, proof["commitment"]) == original, "REBUILD")
    if group == "blind":
        check(digest(entry._payload(cards, predictions, missing)) == proof["commitment"], "CALIBRATION")
    return cards, predictions


def join(cards, predictions, answers):
    rows = []
    for card, prediction, answer in zip(cards, predictions, answers, strict=True):
        check(card["case"] == prediction["case"] == answer["case"]
              and digest(card) == prediction["card_sha256"], "JOIN")
        view = entry_view(card) if "geometry" in answer else None
        rows.append(dict(card=card, model=prediction, owner=answer, view=view))
    return rows


def score(entries, positions):
    """Never regrade a forecast with the corrected presentation, or credit another bar's opening."""
    wanted = [r for r in entries if r["owner"]["action"] == "OPEN"]
    return dict(
        entries=len(entries), positions=len(positions),
        opposite=[r["card"]["case"] for r in entries if r["view"]["position"] == "OPPOSITE"],
        geometry=sum(r["model"]["near"] == r["owner"]["geometry"] for r in entries),
        action=sum(r["model"]["action"] == r["owner"]["action"] for r in entries),
        holding=sum(r["model"]["action"] == r["owner"]["action"] for r in positions),
        opened=sum(r["model"]["action"] == "OPEN" for r in entries),
        requested=len(wanted), found=sum(r["model"]["action"] == "OPEN" for r in wanted),
        selected=sum(r["model"]["selected"] for r in wanted),
        missed=[r["card"]["case"] for r in wanted if r["model"]["action"] != "OPEN"],
    )


def collect(raw):
    index = form.public_file(form.ROOT / form.ARCHIVE / "index.html", form.INDEX_SHA)
    proofs = {g: form.credentials(index, g) for g in form.CASES}
    sheet = validate(raw, proofs)
    check(form.OUTPUT.read_bytes() == form.render(form.ROOT, form.INDEX_SHA), "ORIGINAL_FORM")
    groups = {g: join(*rebuild(g, proofs[g]), sheet[g]["answers"]) for g in form.CASES}
    return score(groups["blind"], groups["holding"]), groups


NOTES = {
    "D02": "本级收盘已在线下。模型先检查在先 30 分钟收盘，随后以平台内为由继续观察，漏掉了这次开空。",
    "D05": "最高价 800 也低于收盘时 EMA21。按均线即可排除多头。模型写成了交点远，近远也判反。",
    "D06": "本级空头方向成立，放量向下突破。模型判断交点远，你判近。在先日线收盘仍在线上。",
    "D07": "保留你的“不做多”。前收 2982 在线下，本根从 2983 开到 2985，仅高出本级线 0.151168 点。"
           "在先 30、60 分钟收盘仍在各自均线下。本例不足以确定贴线容差。",
    "D08": "本级和上级都在线下。模型把交点判远，你判近。只放宽上级条件无法纠正这张。",
    "D09": "双方都判远。你允许放量先试一手。前后两根跨夜盘和日盘，量比约 7.20，不据此设通用门槛。",
    "D10": "收盘在均线上，死叉不能单独支持做空。原判断只写了交点远。",
    "D11": "成交量约为前根的 5.63 倍，收盘仍在线下。放量不能推翻多头方向限制。",
    "H01": "原管理规则因回到开仓平台清仓，你选择继续持有。需要区分回踩和真正失效。",
    "H02": "模型在首次管理时发出加仓意图，你选择交上级。10:32 建仓，10:45 决策，"
           "最后已知 30 分钟收线在 10:15。交接意向与上级开始接管应分开记录。",
}


def comparison(row):
    card, model, owner, view = (row[k] for k in ("card", "model", "owner", "view"))
    case = card["case"]
    last = card["candles"][-1]
    mine, theirs = ACTIONS[model["action"]], ACTIONS[owner["action"]]
    if view:
        mine = f'{NEAR[model["near"]]} · {mine}'
        theirs = f'{NEAR[owner["geometry"]]} · {theirs}'
        cause = {"FAR": "交点远", "RANGE": "平台内"}[model["reason"]]
        caption = view["reason"]
        original = entry._section(card)
    else:
        caption = "持仓管理"
        cause = "回到平台" if "OPENING_PLATFORM_RETURN" in model["reasons"] else "加仓意图"
        original = holding._section(card)
    cls = "diff" if mine != theirs else ""
    close = format(D(last["close"]).normalize(), "f")
    line = (f'<tr><td><a href="#{case}">{case}　{escape(card["contract"])} {card["frequency"]}</a></td>'
            f'<td>{close}</td><td>{D(last["ema"]):.3f}</td><td>{caption}</td>'
            f'<td>{mine} <small>({cause})</small></td><td class="{cls}">{theirs}</td></tr>')
    note = f'<blockquote>原批注　{escape(owner["note"])}</blockquote>' if owner["note"] else ""
    panel = original.split("<label>", 1)[0].split(">", 1)[1]
    detail = (f'<article id="{case}"><a href="#all">返回对照表 ↑</a>'
              f'<p>原模型　{mine}（{cause}）　　 你的判断　<strong>{theirs}</strong></p>'
              f'{note}<p>{NOTES.get(case, caption + "。当根可以直接排除。")}</p>'
              f'{panel}<small>回测编号　{model["run"]}</small></article>')
    return line, detail

def account_table(groups, audit):
    for row in groups["blind"] + groups["holding"]:
        product = row["card"]["contract"][:-4].lower()
        check(audit["forward"]["runs"][product] == row["model"]["run"], "ACCOUNT_LINK")
    lines, examples = [], []
    for key, title in (("universe", "2023.01 – 2024.03"), ("forward", "2024.07 – 2026.06")):
        data = audit[key]
        cells = []
        for field in ("cross", "initial_signal", "initial_fill", "add_signal", "add_fill"):
            values = data[field]
            cells.append(f'<td>{values["OPPOSITE"]:,} / {sum(values.values()):,}</td>')
        lines.append(f'<tr><td>{title}</td>{"".join(cells)}</tr>')
        for item in data["examples"]:
            side = "多" if item["side"] == "LONG" else "空"
            kind = {"initial": "首仓", "add": "加仓"}[item["kind"]]
            labels = {"ALIGNED": "同侧", "OPPOSITE": "反侧", "ON_LINE": "压线"}
            before = direction(item["side"], item["close"], item["ema"])
            change = labels[before] + " → " + labels[item["position"]]
            when = entry.AT(item["signal"]).astimezone(entry.LOCAL).strftime("%Y-%m-%d %H:%M")
            net = f'{D(item["round_net"]):,.2f}' if item["round_closed"] else "尚未平仓"
            examples.append(f'<tr><td>{item["contract"]} {item["frequency"]} {side} · {kind}</td><td>{when}</td>'
                            f'<td>{D(item["close"]):.2f}</td><td>{D(item["ema"]):.3f}</td>'
                            f'<td>{entry._local(item["receipt"])}</td><td>{D(item["price"]):.2f}</td>'
                            f'<td>{change}</td><td>{net}</td></tr>')
    return f"""<h2>回测中心原账 · 信号与成交分开核对</h2>
<p>20 品种 × 2 个已研究窗口，每品种独立账户，一跳滑点。每格为“均线反侧次数 / 总次数”。
交叉后可继续观察，后续达标才发申请。成交价与信号收盘时的本级 EMA21 比较。</p>
<div class="scroll"><table><tr><th>窗口</th><th>交叉</th><th>首仓申请</th><th>首仓成交</th><th>加仓申请</th><th>加仓成交</th></tr>
{''.join(lines)}</table></div><h3>成交价在均线反侧或压线的原始记录</h3>
<div class="scroll"><table><tr><th>合约</th><th>信号时间</th><th>收盘</th><th>EMA21</th><th>回执时间</th><th>成交价</th>
<th>信号 → 成交</th><th>整轮净额（元）</th></tr>{''.join(examples)}</table></div>
<p>北京时间。整轮包括后续加减仓与费用，仅说明原账结果。不能据此删除成交或推算改变规则后的收益。</p>"""


def render(result, groups, audit):
    lines, cards = zip(*(comparison(r) for r in groups["blind"] + groups["holding"]), strict=True)
    metrics = "".join(f'<div>{title}<strong>{result[key]} / {result[total]}</strong></div>'
                      for title, key, total in (("该开的图中识别到", "found", "requested"),
                                                ("交点近远一致", "geometry", "entries"),
                                                ("入场动作一致", "action", "entries"),
                                                ("持仓动作一致", "holding", "positions")))
    return f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'">
<title>苏冰 · 14 张批注复核</title>
<style>
body{{font:16px/1.6 system-ui;color:#183548;background:#f1f5f6;margin:0 auto;max-width:1100px;padding:18px}}
header,section,article{{padding:22px;background:white;border-radius:12px;margin-bottom:16px}}
header{{background:#103448;color:white}}h1,h2,p{{margin:6px 0 12px}}h1{{font-size:26px}}h2{{font-size:20px}}
a{{color:#056668;text-underline-offset:3px}}.diff,blockquote{{background:#fff2df;color:#8b470d;font-weight:650}}
blockquote{{padding:10px;margin:0}}.numbers{{display:grid;grid-template-columns:repeat(4,1fr);gap:10px}}
.numbers div{{border-top:1px solid #4f7789;padding:10px 0}}.numbers strong{{display:block;font-size:24px;color:#88ecda}}
.numbers div:first-child strong{{color:#ffd194}}.scroll{{overflow:auto}}table{{border-collapse:collapse;width:100%}}
td,th{{text-align:left;padding:8px;border-bottom:1px solid #dfe8eb;white-space:nowrap;font-size:14px}}
th{{background:#ecf3f4}}small{{overflow-wrap:anywhere;color:#576f79}}article{{display:none}}
article:target{{display:block;scroll-margin-top:10px}}svg{{width:100%;fill:#445965;font-size:13px}}
@media(max-width:700px){{body{{padding:8px;font-size:14px}}section,header,article{{padding:12px}}
.numbers{{grid-template-columns:1fr 1fr}}article{{overflow:auto}}svg{{min-width:740px}}h1{{font-size:22px}}}}
@media print{{article{{display:block;break-before:page}}td,th{{font-size:10px;padding:3px}}}}
</style></head><body><header>归一量化　/　苏冰 · 已答图复核
<h1>先用均线定方向，再看交叉和成交量</h1><div class="numbers">{metrics}</div>
原模型没有一张判开仓。你选择了 {"、".join(result["missed"])}，其中 D09 只试一手。
这些数字衡量判断是否一致，不代表交易胜率。</header>
<section id="all"><h2>14 张原图与批注</h2>
<p>点击题号查看当时的图和分歧。橙色表示近远或动作不一致。方向按本级收盘和 EMA21 单列，
没有改写原模型的理由。{"、".join(result["opposite"])} 可按方向排除。</p>
<div class="scroll"><table><tr><th>题号 · 合约</th><th>收盘</th><th>EMA21</th><th>当时能确定的事实</th>
<th>原模型与理由</th><th>你的判断</th></tr>{''.join(lines)}</table></div></section>
{''.join(cards)}<section>{account_table(groups, audit)}</section>
<small>原模型为 daily 单品种回测。14 张图均未标记熟图。原图标题曾将交叉写成方向，历史窗口也已使用，不能作为独立样本外证明。
本页只读。答卷 SHA-256　{ANSWER_PIN}　核验摘要　{digest(audit)}</small></body></html>""".encode()


def save_new(path, raw, *, verify):
    """Only two new review artifacts. A hard link fails atomically if the target already exists."""
    check(path in (ANSWERS, REPORT) and path.parent == OUTPUT and path.resolve() == path, "NEW_OUTPUT")
    if not verify and not path.exists():
        OUTPUT.mkdir(exist_ok=True)
        with TemporaryDirectory(dir=OUTPUT) as tmp:
            staged = Path(tmp) / "new"
            staged.write_bytes(raw)
            os.link(staged, path)
    check(path.is_file() and path.read_bytes() == raw, "READBACK")


if __name__ == "__main__":
    from scripts.research import subing_direction_audit

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--answers", type=Path, default=ANSWERS)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    raw = args.answers.read_bytes()
    result, groups = collect(raw)
    print(json.dumps(result, ensure_ascii=False), flush=True)
    audit = subing_direction_audit.collect()
    html = render(result, groups, audit)
    save_new(ANSWERS, raw, verify=args.check)
    save_new(REPORT, html, verify=args.check)
    print(REPORT, sha256(html).hexdigest())
    print(json.dumps({w: {k: v for k, v in data.items() if k != "runs"} for w, data in audit.items()}))
