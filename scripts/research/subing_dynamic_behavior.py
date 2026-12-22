"""Offline behavior audit. Neither the answers nor the new charts feed the strategy.

For each fixed slot, take the first owned CROSS, even if unsupported or skipped.
No replacement by outcome, model label, another period or a later breakout.
The two months have already been used in research. Only the presentation is blind.
"""
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal
import gzip
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import re

from app.backtest_center.codec import digest, encode
from scripts.research import subing_course_human as human
from scripts.research.subing_direction import entry_view

ROOT = Path(__file__).resolve().parents[2]
BLIND = ROOT / "output/subing-dynamic-20261222/blind"
STUDY = "subing_dynamic_v1"
AT = datetime.fromisoformat
LOCAL = timezone(timedelta(hours=8))
SLOTS = (
    ("2026-05", "ap", "15m", "LONG"), ("2026-05", "c", "15m", "SHORT"),
    ("2026-05", "cf", "30m", "LONG"), ("2026-05", "fg", "30m", "SHORT"),
    ("2026-05", "i", "60m", "LONG"), ("2026-05", "j", "60m", "SHORT"),
    ("2026-06", "m", "15m", "LONG"), ("2026-06", "ma", "15m", "SHORT"),
    ("2026-06", "oi", "30m", "LONG"), ("2026-06", "p", "30m", "SHORT"),
    ("2026-06", "sr", "60m", "LONG"), ("2026-06", "ta", "60m", "SHORT"),
)
PROTOCOL = dict(study=STUDY, variant="daily", window="forward", ticks=1, slots=SLOTS,
                method="FIRST_OWNED_CROSS_BY_TRADING_MONTH_NO_REPLACEMENT",
                bars=60, response="NEAR_FAR_AND_OPEN_OBSERVE_SKIP_ACTUAL_VOLUME", exclude_seen=True)
CHOICES = ("OPEN", "OBSERVE", "SKIP")
# This exact, already answered page must remain reproducible, including its misleading labels.
ORIGINAL_PAGE = "c97b870193adc3bc0118f8f8d911b320b83d62ee0f0730a8ebedcc465c1ea412"


def check(ok, code):
    if not ok:
        raise ValueError("DYNAMIC_BEHAVIOR_" + code)


def _index(record, window, product):
    snap, result = record["snapshot"], record["result"]
    check((snap["study"], snap["window"], snap["product"], snap["variant"], snap["ticks"])
          == (STUDY, window, product, "daily", 1) and digest(snap) == record["run_id"]
          and digest(result) == record["result_sha256"], "RUN")
    filters, applications = (result["report"][k] for k in ("filters", "applications"))
    check(digest(filters) == snap["filters"] and snap["selected"] == digest([
        {k: v for k, v in a.items() if k != "status"} for a in applications
    ]), "DECISIONS")
    events, crosses, selected = {}, {}, {}
    for event in filters:
        key = human._key(event)
        check(key not in events and re.fullmatch(product.upper() + r"\d{4}", key[0])
              and key[1] in ("15m", "30m", "60m") and key[3] in ("LONG", "SHORT")
              and event["source"] and event["near"] in ("NEAR", "FAR", "UNPROVEN")
              and event["action"] in CHOICES and bool(event["reason"])
              and (event["action"] == "OPEN") == (event["reason"] == "PASS"), "EVENT")
        if event["kind"] == "CROSS":
            check(AT(event["cross_at"]) == key[2], "CROSS")
            crosses[key] = event
        else:
            check(event["kind"] == "BREAK" and AT(event["cross_at"]) < key[2], "BREAK")
        events[key] = event
    by_clock = {}
    for app in applications:
        key = human._key(app)
        event = events.get(key)
        clock = key[0], key[2]
        check(clock not in by_clock and event and event["action"] == "OPEN" and app["status"]
              and all(event[k] == app[k] for k in ("kind", "source", "cross_at")), "APPLICATION")
        selected[key] = app["status"]
        by_clock[clock] = app
    return crosses, selected, by_clock


def _match(label, index):
    crosses, selected, by_clock = index
    key = human._key(label)
    row = human._match(label, crosses, selected)
    event = crosses.get(key)
    other = by_clock.get((key[0], key[2]))
    if other and other["frequency"] == key[1]:
        other = None
    return dict(row, action=event["action"] if event else None,
                other_frequency=other["frequency"] if other else None,
                other_side=other["side"] if other else None, other_kind=other["kind"] if other else None)


def _scores(rows):
    summary = human._scores(rows)
    summary["other_frequency_cases"] = [r["case"] for r in rows if r["other_frequency"]]
    summary["near_wrong_cases"] = [r["case"] for r in rows if r["near"] in ("NEAR", "FAR")
                                   and r["near"] != r["human_near"]]
    for era in ("original", "corrected"):
        group = summary[era]
        answers = [r for r in rows if r[era] is not None]
        comparable = [r for r in answers if r["action"] is not None]
        matrix = {choice: dict.fromkeys(CHOICES, 0) for choice in CHOICES}
        for row in comparable:
            reply = {"OPEN_" + row["side"]: "OPEN", "DO_NOT_OPEN": "SKIP", "OBSERVE": "OBSERVE"}[row[era]]
            matrix[reply][row["action"]] += 1
        group["action"] = dict(answers=len(answers), missing=len(answers) - len(comparable),
                               agree=sum(matrix[c][c] for c in CHOICES), matrix=matrix)
        for stage in ("passed", "selected"):
            missed = [r for r in comparable if r[era].startswith("OPEN_") and not r[stage]]
            extra = [r for r in comparable if not r[era].startswith("OPEN_") and r[stage]]
            group[stage].update(missed_cases=[r["case"] for r in missed], extra_cases=[r["case"] for r in extra],
                                other_frequency_cases=[r["case"] for r in missed if r["other_frequency"]],
                                displaced_cases=[r["case"] for r in missed if r["passed"] and r["other_frequency"]],
                                missed_reasons=dict(Counter(r["reason"] if not r["passed"] else
                                                            "OTHER_FREQUENCY" if r["other_frequency"] else "NOT_SELECTED"
                                                            for r in missed)))
    return summary


def compare(jm_record, sa_record):
    """Rows in the action matrix are human decisions, columns are filter decisions."""
    indexes = {"jm": _index(jm_record, "development", "jm"), "sa": _index(sa_record, "universe", "sa")}
    rows = [_match(label, indexes[label["product"]]) for label in human.answers()]
    groups = {"all": rows, "V01–V06": [r for r in rows if r["case"] in human.V_CASES]}
    for product, freq in sorted({(r["product"], r["frequency"]) for r in rows}):
        groups[product + "_" + freq] = [r for r in rows if (r["product"], r["frequency"]) == (product, freq)]
    return dict(scope="HISTORICAL_ANSWERED_CHARTS_ONLY", independent_score=None,
                answer_pin=human.ANSWER_PIN, v_pin=human.V_PIN, runs=[jm_record["run_id"], sa_record["run_id"]],
                revisions=[r["case"] for r in rows if r["original"] != r["corrected"]],
                summary={k: _scores(v) for k, v in groups.items()}, rows=rows)


def _first(crosses, month, frequency, side):
    candidates = [k for k, row in crosses.items() if (k[1], k[3]) == (frequency, side)
                  and row["trading_day"][:7] == month]
    if not candidates:
        return None
    key = min(candidates, key=lambda k: k[2])
    check(sum(k[2] == key[2] for k in candidates) == 1, "AMBIGUOUS_OWNER")
    return crosses[key]


def _physical(directory, product, contract, pin):
    path = directory / "segments" / (pin + ".gz")
    check(path.resolve() == path, "PHYSICAL_PATH")
    raw = gzip.decompress(path.read_bytes())
    check(sha256(raw).hexdigest() == pin, "PHYSICAL_PIN")
    data = json.loads(raw)
    check((data["product"], data["physical_contract"]) == (product, contract), "PHYSICAL_IDENTITY")
    return data


def _card(case, event, physical):
    """Allowlist facts for the page. Never pass a report or strategy event to the renderer."""
    contract, freq, at, side = human._key(event)
    day = event["trading_day"]
    check(contract == physical["physical_contract"] and event["kind"] == "CROSS", "TARGET")
    cross, = [r for r in physical["crossings"][freq] if AT(r["bar_end"]) == at]
    check((cross["physical_contract"], cross["frequency"], cross["direction"], cross["trading_day"],
           cross["source"]) == (contract, freq, side, day, event["source"]), "CROSS_SOURCE")
    known = AT(cross["confirmed_at"])
    check(at <= known <= at + timedelta(seconds=2), "KNOWN_AT")

    def bars(period, *, prior=False):
        data = physical["frequencies"][period]
        check(data["owned_status"] == "VERIFIED", "FREQUENCY")
        return [r for r in data["bars"] if AT(r["bar_end"]) < at or
                (not prior and AT(r["bar_end"]) == at)]

    def verify(rows, *, prior=False):
        ends = [AT(b["bar_end"]) for b in rows]
        check(ends and ends == sorted(set(ends)) and all(
            b["completed"] and b["quality"] == "VERIFIED" and b["source"]
            and end <= AT(b["confirmed_at"])
            and (AT(b["confirmed_at"]) < at if prior or end < at else AT(b["confirmed_at"]) <= known)
            for b, end in zip(rows, ends, strict=True)), "PREFIX")

    local = bars(freq)[-PROTOCOL["bars"]:]
    verify(local)
    last = local[-1]
    check(len(local) == PROTOCOL["bars"] and AT(last["bar_end"]) == at and AT(last["confirmed_at"]) == known
          and last["source"] == event["source"] and last["phase"] == "OWNED" and last["trading_day"] == day
          and all(b["factor_ready"] and b["epoch"] == last["epoch"] for b in local), "CHART")
    opening = [b for b in bars("15m") if b["trading_day"] == day and b["phase"] == "OWNED"]
    verify(opening)
    uppers = {}
    for period in {"15m": ("30m", "60m", "1d"), "30m": ("60m", "1d"), "60m": ("1d",)}[freq]:
        pair = bars(period, prior=True)[-2:]
        verify(pair, prior=True)
        check(len(pair) == 2 and pair[0]["epoch"] == pair[1]["epoch"]
              and all(b["ema"] is not None for b in pair), "UPPER")
        uppers[period] = [dict(bar_end=b["bar_end"], close=b["close"], ema=b["ema"]) for b in pair]
    keys = ("bar_end", "open", "high", "low", "close", "volume", "ema", "dif", "dea")
    return dict(case=case, contract=contract, frequency=freq, at=event["at"], trading_day=day, side=side,
                candles=[{key: b[key] for key in keys} for b in local], uppers=uppers,
                opening={key: opening[0][key] for key in ("bar_end", "high", "low")},
                closes=[b["close"] for b in opening[1:]])


def _local(at):
    return AT(at).astimezone(LOCAL).strftime("%m-%d %H:%M")


def _chart(candles):
    # Coordinates are presentation only. No strategy arithmetic uses rendered values.
    rows = [{k: float(v) for k, v in r.items() if k != "bar_end"} for r in candles]
    top = max(max(b["high"], b["ema"]) for b in rows)
    bottom = min(min(b["low"], b["ema"]) for b in rows)
    scale = max(abs(b[k]) for b in rows for k in ("dif", "dea")) or 1
    volume = max(b["volume"] for b in rows) or 1

    def price(value):
        return 196 - (value - bottom) / (top - bottom or 1) * 180

    def macd(value):
        return 283 - value / scale * 55

    xs = [72 + i * 14 for i in range(len(rows))]
    parts = ['<svg viewBox="0 0 920 460" role="img" aria-label="收盘图，均线，MACD 双线和成交量">',
             '<rect width="920" height="460" fill="white"/>',
             f'<rect x="{xs[-1]-7}" y="6" width="14" height="424" fill="#fff2ce"/>']
    for y, value in ((16, top), (196, bottom), (228, scale), (283, 0), (338, -scale), (370, volume)):
        parts.append(f'<path d="M64 {y}H912" stroke="#d5dee7"/><text x="2" y="{y+5}">{value:.6g}</text>')
    for x, row, raw in zip(xs, rows, candles, strict=True):
        color = "#c3353c" if row["close"] >= row["open"] else "#087968"
        upper, lower = sorted([price(row["open"]), price(row["close"])])
        h = row["volume"] / volume * 60
        title = _local(raw["bar_end"]) + "  " + "  ".join(f"{k} {v}" for k, v in raw.items() if k != "bar_end")
        parts.extend([f'<g fill="{color}"><title>{escape(title)}</title>',
                      f'<path d="M{x} {price(row["high"]):.2f}V{price(row["low"]):.2f}" stroke="{color}"/>',
                      f'<rect x="{x-4}" y="{upper:.2f}" width="8" height="{max(1, lower-upper):.2f}"/>',
                      f'<rect x="{x-4}" y="{430-h:.2f}" width="8" height="{h:.2f}"/></g>'])
    for key, fn, color in (("ema", price, "#7651a9"), ("dif", macd, "#1164bd"), ("dea", macd, "#c56811")):
        points = " ".join(f"{x},{fn(b[key]):.2f}" for x, b in zip(xs, rows, strict=True))
        parts.append(f'<polyline fill="none" stroke="{color}" stroke-width="1.7" points="{points}"/>')
    for idx in (0, len(candles)//2, -1):
        parts.append(f'<text x="{max(64, min(820, xs[idx]-40))}" y="452">{_local(candles[idx]["bar_end"])}</text>')
    return "".join(parts) + "</svg>"


def _section(card, *, archived=False):
    case = card["case"]
    candles, opening = card["candles"], card["opening"]
    last, prev = candles[-1], candles[-2]
    if archived:
        direction = "金叉 · 看多" if card["side"] == "LONG" else "死叉 · 看空"
    else:
        view = entry_view(card)
        direction = view["cross"] + " · " + view["reason"]
    upper = "".join(
        f'<tr><td>{freq}</td><td>{_local(b["bar_end"])}</td><td>{Decimal(b["close"]):f}</td>'
        f'<td>{Decimal(a["ema"]):.3f} → {Decimal(b["ema"]):.3f}</td></tr>'
        for freq, (a, b) in card["uppers"].items())
    closes = "、".join(str(Decimal(v)) for v in card["closes"]) or "尚无"
    return f"""<section data-case="{case}">
<h2>{case}　{escape(card["contract"])}　{card["frequency"]}　{direction}</h2>
<p>交易日 {escape(card["trading_day"])}　·　图截至北京时间 {_local(card["at"])}　·　最右侧浅黄色为当根</p>
<p><b style="color:#7651a9">EMA21</b>　<b style="color:#1164bd">DIF</b>　
<b style="color:#c56811">DEA</b>　·　下栏为成交量，红涨绿跌</p>
{_chart(candles)}
<p>收盘 {Decimal(last["close"]):f}　EMA21 {Decimal(last["ema"]):.3f}　DIF {float(last["dif"]):.4f}　
DEA {float(last["dea"]):.4f}　成交量 {Decimal(prev["volume"]):f} → {Decimal(last["volume"]):f}</p>
<table><tr><th>上级</th><th>在先收线</th><th>收盘</th><th>EMA21 前根 → 最新</th></tr>{upper}</table>
<p>本交易日首根 15m（{_local(opening["bar_end"])}）区间 {Decimal(opening["low"]):f}–{Decimal(opening["high"]):f}。
其后已完成的 15m 收盘依次为 {closes}。</p>
<label>交点离零轴 <select name="geometry"><option value="">未答</option>
<option value="NEAR">近</option><option value="FAR">远</option></select></label>
<label>当根决定 <select name="action"><option value="">未答</option>
<option value="OPEN">开仓</option><option value="OBSERVE">继续观察</option><option value="SKIP">放弃</option></select></label>
<label><input type="checkbox" name="seen">已见过此图</label>
<label>理由 <input name="note" placeholder="可选"></label></section>"""


def _page(cards, commitment):
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';
script-src 'unsafe-inline'; form-action 'none'; base-uri 'none'">
<title>苏冰 · 收盘判断</title><style>
body{font:16px/1.55 system-ui;color:#153045;background:#edf2f6;max-width:980px;margin:24px auto;padding:0 10px}
section{background:white;padding:18px;margin:22px 0;border-radius:12px;break-inside:avoid}
h2{font-size:20px;margin:0}p{margin:8px 0}svg{width:100%;font-size:13px;fill:#40556a}
table{border-collapse:collapse;width:100%;font-size:14px}td,th{text-align:left;padding:5px;background:#f5f8fb}
input,select,button{font:inherit;padding:5px}label{display:inline-block;margin:7px 12px 5px 0}
button{background:#135b72;color:white;border:0;border-radius:6px;padding:8px 16px}
code{overflow-wrap:anywhere}footer{position:sticky;bottom:0;background:#edf2f6;padding:10px}
</style><body><h1>苏冰 · 收盘判断</h1>
<p>假设空仓。只根据当时已知的图和真实成交量，判断交叉离零轴近远，以及是否按图示方向开仓、继续等信号或放弃。
无需推测下一根走势。遇到熟图请勾选，无法判断可留空。</p>
<p>本页离线使用。可分次导出当前答案，刷新或关闭前请先保存。</p>
<small>判断封存摘要　<code id="pin">""" + commitment + "</code></small>" + "".join(
        _section(card, archived=commitment == ORIGINAL_PAGE) for card in cards) + """
<footer><button id="save">导出本地答案</button>　<span id="count"></span></footer>
<script>
const cards = [...document.querySelectorAll('section')];
function answers() {
  return cards.map(s => ({case:s.dataset.case, geometry:s.querySelector('select[name=geometry]').value || null,
      action:s.querySelector('select[name=action]').value || null, seen:s.querySelector('[name=seen]').checked,
      note:s.querySelector('[name=note]').value}));
}
function count() {
  document.getElementById('count').textContent = '完整作答 ' +
    answers().filter(a => a.geometry && a.action).length + ' / ' + cards.length;
}
document.addEventListener('change',count);
count();
document.getElementById('save').onclick = () => {
  const data = {commitment:document.getElementById('pin').textContent, answers:answers()};
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
  a.download = 'subing-replies.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
</script></body></html>"""


def _payload(cards, predictions, missing):
    return dict(protocol=PROTOCOL, cards_sha256=digest(cards), predictions=predictions,
                missing_slots=missing, calibration_pin=human.ANSWER_PIN)


def _publish(cards, predictions, missing, *, excluded=None):
    from scripts.research.subing_v5_universe import seal

    check(cards and [x["case"] for x in cards] == [x["case"] for x in predictions], "CARDS")
    payload = _payload(cards, predictions, missing)
    if excluded is not None:
        payload.update(protocol=dict(PROTOCOL, screening="LOCAL_EMA21_CLOSE_SLOPE_V1"),
                       excluded=excluded)
    pin = digest(payload)
    folder = BLIND if excluded is None else BLIND / "screened" / pin
    private = folder / "sealed" / "predictions.json"
    page = folder / "public" / "index.html"
    check(private.resolve() == private and page.resolve() == page, "OUTPUT")
    seal(private, encode(payload).encode())
    html = _page(cards, pin).encode()
    seal(page, html)
    return dict(scope="HISTORICAL_BLIND_PRESENTATION_ONLY", questions=len(cards), unanswered=len(cards),
                missing_slots=missing, independent_score=None, page=page.relative_to(ROOT).as_posix(),
                page_sha256=sha256(html).hexdigest(), commitment=pin, protocol=digest(payload["protocol"]))


def collect_cards(records):
    """Rebuild all prespecified slots without publishing or reading responses."""
    from scripts.research import subing_course_forward as forward
    from scripts.research.subing_atr_breadth import PRODUCTS

    check(forward.OUTPUT.resolve() == forward.OUTPUT, "INPUT_PATH")
    manifests = forward.manifests(PRODUCTS)
    check(digest(manifests) == forward.FACTORS_PIN, "FACTORS")
    prior = {human._key(r) for r in human.answers()}
    cards, predictions, missing = [], [], []
    for number, (month, product, freq, side) in enumerate(SLOTS, 1):
        case = f"D{number:02}"
        record = records[product]
        crosses, selected, _ = _index(record, "forward", product)
        manifest, snap = manifests[product], record["snapshot"]
        check(snap["rank"] == manifest["rank"] and snap["factors"] == manifest["pins"]
              and (snap["start"], snap["end"]) == (forward.START, forward.END), "MARKET")
        event = _first(crosses, month, freq, side)
        if event is None:
            missing.append(case)
            continue
        key = human._key(event)
        check(key not in prior, "ALREADY_ANSWERED")
        pin = manifest["pins"][event["contract"]]
        cards.append(_card(case, event, _physical(forward.OUTPUT, product, event["contract"], pin)))
        predictions.append(dict(case=case, run=record["run_id"], factors=pin, source=event["source"],
                                near=event["near"], action=event["action"], reason=event["reason"],
                                selected=key in selected, card_sha256=digest(cards[-1])))
    return cards, predictions, missing


def prepare_blind(records):
    """Reproduce the signed original. For new sheets never replace an excluded slot with a later cross."""
    cards, predictions, missing = collect_cards(records)
    if digest(_payload(cards, predictions, missing)) == ORIGINAL_PAGE:
        return _publish(cards, predictions, missing)
    pending, decisions, excluded = [], [], []
    for card, prediction in zip(cards, predictions, strict=True):
        view = entry_view(card)
        if view["eligible"]:
            pending.append(card)
            decisions.append(prediction)
        else:
            excluded.append(dict(prediction=prediction, direction=view))
    if not pending:
        return dict(scope="NO_ELIGIBLE_CHARTS", questions=0, unanswered=0, missing_slots=missing,
                    excluded=[row["prediction"]["case"] for row in excluded], independent_score=None)
    return _publish(pending, decisions, missing, excluded=excluded)
