"""One receipt-backed decision per product. No later candles or answers in the public page."""
from datetime import date, timedelta
from decimal import Decimal
from hashlib import sha256
from html import escape

from app.backtest_center.codec import digest, encode
from app.backtest_center.native_signal_bars import INTRADAY_AVAILABILITY
from scripts.research import subing_course_forward as forward
from scripts.research import subing_dynamic_behavior as behavior

ROOT = behavior.ROOT
HOLDING = ROOT / "output/subing-dynamic-20261222/holding"
AT = behavior.AT
PROTOCOL = dict(study=behavior.STUDY, window="forward", variant="daily", ticks=1, slots=("jm", "sa"),
                first_trading_day="2026-04-20", method="FIRST_FLAT_OPEN_FILL_FIRST_MANAGEMENT_NO_REPLACEMENT",
                bars=60, response="HOLD_REDUCE_CLEAR_ADD_HANDOVER", exclude_seen=True)


def check(ok, reason):
    if not ok:
        raise ValueError("HOLDING_REVIEW_" + reason)


def _first(report, applications):
    """Never upgrade a missing first management observation to a later round."""
    fills = report["native_fills"]
    times = [AT(f["native_fill_at"]) for f in fills]
    check(times == sorted(set(times)), "FILL_ORDER")
    index = next((i for i, f in enumerate(fills) if f["position_effect"] == "OPEN"
                  and f["positions_before"] == {} and f["trading_day"] >= PROTOCOL["first_trading_day"]), None)
    if index is None:
        return None
    fill, opened = fills[index], times[index]
    key, side, qty = fill["contract"], fill["direction"], fill["quantity"]
    signal, known = AT(fill["signal_bar_end"]), AT(fill["signal_available_at"])
    app = applications.get((key, signal))
    check(app and app["status"] == "QUEUED" and app["side"] == side and app["origin"] == fill["origin"]
          and fill["role"] == "OPEN" and fill["native_trade_id"] and fill["native_order_id"]
          and known == signal + INTRADAY_AVAILABILITY and known < AT(fill["native_order_at"])
          == AT(fill["modeled_fill_at"]) == opened - timedelta(minutes=1), "ENTRY")
    check(type(qty) is int and qty > 0 and Decimal(fill["price"]) > 0
          and fill["positions_after"] == {key: qty if side == "LONG" else -qty}, "POSITION")
    (attempt, order), = [(a, o) for a in report["attempts"] for o in a["orders"]
                         if o.get("native_order_id") == fill["native_order_id"]]
    check(not attempt.get("add_to") and attempt["decision"]
          and all(attempt[k] == fill[k] for k in ("contract", "signal_id", "signal_bar_end", "role", "origin"))
          and all(order[k] == fill[k] for k in ("direction", "position_effect", "native_order_at"))
          and order["filled"] == qty <= order["quantity"] and AT(order["candidate_bar_end"]) == opened, "ORDER")
    # If risk or rollover intervened before the first management close, do not follow
    # the next position, even if it has the same contract, direction and quantity.
    stop = times[index + 1] if index + 1 < len(times) else None
    points = [p for p in report["management"] if opened < AT(p["at"]) and (not stop or AT(p["at"]) < stop)]
    if not points:
        return None
    point = min(points, key=lambda p: AT(p["at"]))
    check(sum(AT(p["at"]) == AT(point["at"]) for p in points) == 1
          and (point["contract"], point["side"], point["quantity"], point["frequency"])
          == (key, side, qty, app["frequency"]), "MANAGEMENT")
    return fill, app, attempt["decision"], point


def _card(case, physical, fill, app, point):
    """Only allow already confirmed facts onto the page. The active basis is the filled entry."""
    at, opened, freq = AT(point["at"]), AT(fill["native_fill_at"]), app["frequency"]
    check(physical["physical_contract"] == fill["contract"] and opened < at, "CONTRACT")

    def bars(period, limit, *, prior=False):
        series = physical["frequencies"][period]
        check(series["owned_status"] == "VERIFIED", "SERIES")
        rows = [r for r in series["bars"] if AT(r["bar_end"]) < at
                or (not prior and AT(r["bar_end"]) == at)][-limit:]
        ends = [AT(r["bar_end"]) for r in rows]
        check(len(rows) == limit and ends == sorted(set(ends)) and all(
            r["completed"] and r["source"] and r["quality"] == "VERIFIED" and r["epoch"] == rows[-1]["epoch"]
            and end <= AT(r["confirmed_at"]) and (AT(r["confirmed_at"]) < at if end < at
                                                 else AT(r["confirmed_at"]) <= at + INTRADAY_AVAILABILITY)
            for end, r in zip(ends, rows, strict=True)), "PREFIX")
        return rows

    local = bars(freq, PROTOCOL["bars"])
    current = local[-1]
    if AT(current["bar_end"]) != at and at.astimezone(behavior.LOCAL).strftime("%H:%M") == "14:50":
        # Intraminute tail obligation. The pinned factor file cannot show a 14:50 minute.
        return None
    check(AT(current["bar_end"]) == at and AT(local[-2]["bar_end"]) <= opened and current["phase"] == "OWNED"
          and all(r["factor_ready"] for r in local), "FIRST_CLOSE")
    entry_bar, = [r for r in local if AT(r["bar_end"]) == AT(app["at"])]
    check(entry_bar["phase"] == "OWNED" and entry_bar["source"] == app["source"]
          and AT(entry_bar["confirmed_at"]) <= AT(fill["signal_available_at"]), "SIGNAL_SOURCE")
    uppers = {}
    for period in {"15m": ("30m", "60m", "1d"), "30m": ("60m", "1d"), "60m": ("1d",)}[freq]:
        pair = bars(period, 2, prior=True)
        check(all(r["ema"] is not None for r in pair), "UPPER")
        uppers[period] = [{k: r[k] for k in ("bar_end", "close", "ema")} for r in pair]
    keys = ("bar_end", "open", "high", "low", "close", "volume", "ema", "dif", "dea")
    return dict(case=case, contract=fill["contract"], side=fill["direction"], frequency=freq,
                entry_at=fill["native_fill_at"], price=fill["price"], quantity=fill["quantity"],
                trading_day=date.fromisoformat(current["trading_day"]).isoformat(), at=point["at"],
                candles=[{k: r[k] for k in keys} for r in local], uppers=uppers)


def _prediction(record, card, pin, fill, owner, point):
    # The manager logs HOLD before the optional add is queued on the same close.
    # Bind the intent only, never include whether its next order filled or was rejected.
    adds = [a for a in record["result"]["report"]["attempts"] if a.get("add_to") == owner
            and a["contract"] == fill["contract"] and AT(a["signal_bar_end"]) == AT(point["at"])]
    check(len(adds) <= 1 and (not adds or (adds[0]["role"] == "OPEN" and point["status"] == "HOLD")),
          "ADD")
    return dict(case=card["case"], run=record["run_id"], factors=pin, entry=fill["native_trade_id"],
                at=point["at"], action="ADD" if adds else point["status"], reasons=point["reasons"],
                handover=point["handover"], card_sha256=digest(card))


def _section(card):
    local = behavior._local
    candles = card["candles"]
    prev, last = candles[-2:]
    direction = "多仓" if card["side"] == "LONG" else "空仓"
    upper = "".join(
        f'<tr><td>{freq}</td><td>{local(b["bar_end"])}</td><td>{Decimal(b["close"]):f}</td>'
        f'<td>{Decimal(a["ema"]):.3f} → {Decimal(b["ema"]):.3f}</td></tr>'
        for freq, (a, b) in card["uppers"].items())
    return f"""<section data-case="{card['case']}">
<h2>{card['case']}　{escape(card['contract'])}　{direction} {card['quantity']} 手　主管 {card['frequency']}</h2>
<p>开仓回执 {local(card['entry_at'])}　成交价 {Decimal(card['price']):f}　·　交易日 {card['trading_day']}</p>
<p>图截至北京时间 {local(card['at'])}，最右侧浅黄色为当根。红涨绿跌，紫线 EMA21，蓝线 DIF，橙线 DEA，下栏为成交量。</p>
{behavior._chart(candles)}
<p>前低 {Decimal(prev['low']):f}　前高 {Decimal(prev['high']):f}　收盘 {Decimal(last['close']):f}　
EMA21 {Decimal(last['ema']):.3f}　DIF {Decimal(str(last['dif'])):.4f}　DEA {Decimal(str(last['dea'])):.4f}</p>
<table><tr><th>上级</th><th>在先收线</th><th>收盘</th><th>EMA21 前根 → 最新</th></tr>{upper}</table>
<label>当根决定 <select name="action"><option value="">未答</option><option value="HOLD">继续持有</option>
<option value="REDUCE">减仓</option><option value="CLEAR">清仓</option><option value="ADD">加仓</option>
<option value="HANDOVER">交上级管理</option></select></label>
<label><input type="checkbox" name="seen">已见过此图</label>
<label>补充 <input name="note" placeholder="手数、周期或理由"></label></section>"""


def _page(cards, pin):
    return """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';
script-src 'unsafe-inline'; form-action 'none'; base-uri 'none'">
<title>苏冰 · 首次持仓判断</title><style>
body{font:16px/1.55 system-ui;color:#153045;background:#edf2f6;max-width:980px;margin:24px auto;padding:0 10px}
section{background:white;padding:18px;margin:22px 0;border-radius:12px;break-inside:avoid}
h2{font-size:20px;margin:0}p{margin:8px 0}svg{width:100%;font-size:13px;fill:#40556a}
table{border-collapse:collapse;width:100%;font-size:14px}td,th{text-align:left;padding:5px;background:#f5f8fb}
input,select,button{font:inherit;padding:5px}label{display:inline-block;margin:7px 12px 5px 0}
button{background:#135b72;color:white;border:0;border-radius:6px;padding:8px 16px}
code{overflow-wrap:anywhere}footer{position:sticky;bottom:0;background:#edf2f6;padding:10px}
</style><body><h1>苏冰 · 首次持仓判断</h1>
<p>按回测中心的实际开仓回执和当时已收线的图，判断第一步如何管理仓位。熟图请勾选，无法判断可留空。</p>
<p>每个品种只展示首次管理时点，后续等你作答后再揭示。答案仅导出到本机，关闭页面前请先保存。</p>
<small>判断封存摘要　<code id="pin">""" + pin + "</code></small>" + "".join(map(_section, cards)) + """
<footer><button id="save">导出持仓答案</button></footer><script>
document.getElementById('save').onclick = () => {
  const answers = [...document.querySelectorAll('section')].map(s => ({
    case:s.dataset.case, action:s.querySelector('select').value || null,
    seen:s.querySelector('[name=seen]').checked, note:s.querySelector('[name=note]').value}));
  const data = {commitment:document.getElementById('pin').textContent, answers};
  const a = document.createElement('a');
  a.href = URL.createObjectURL(new Blob([JSON.stringify(data,null,2)],{type:'application/json'}));
  a.download = 'subing-holding-replies.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
};
</script></body></html>"""


def collect_cards(records: dict):
    from scripts.research.subing_atr_breadth import PRODUCTS

    check(forward.OUTPUT.resolve() == forward.OUTPUT, "INPUT_PATH")
    manifests = forward.manifests(PRODUCTS)
    check(digest(manifests) == forward.FACTORS_PIN, "FACTORS")
    cards, predictions, missing = [], [], []
    for number, product in enumerate(PROTOCOL["slots"], 1):
        case = f"H{number:02}"
        record = records[product]
        _, _, applications = behavior._index(record, "forward", product)
        manifest, snap = manifests[product], record["snapshot"]
        check(snap["rank"] == manifest["rank"] and snap["factors"] == manifest["pins"]
              and (snap["start"], snap["end"]) == (forward.START, forward.END), "MARKET")
        picked = _first(record["result"]["report"], applications)
        if picked is None:
            missing.append(case)
            continue
        fill, app, owner, point = picked
        pin = manifest["pins"][fill["contract"]]
        physical = behavior._physical(forward.OUTPUT, product, fill["contract"], pin)
        card = _card(case, physical, fill, app, point)
        if card is None:
            missing.append(case)
            continue
        cards.append(card)
        predictions.append(_prediction(record, card, pin, fill, owner, point))
    return cards, predictions, missing


def prepare(records: dict) -> dict:
    from scripts.research.subing_v5_universe import seal

    cards, predictions, missing = collect_cards(records)

    private, page = HOLDING / "sealed/predictions.json", HOLDING / "public/index.html"
    check(private.resolve() == private and page.resolve() == page, "OUTPUT")
    payload = dict(protocol=PROTOCOL, cards_sha256=digest(cards), predictions=predictions, missing_slots=missing)
    seal(private, encode(payload).encode())
    commitment = digest(payload)
    html = _page(cards, commitment).encode()
    seal(page, html)
    return dict(scope="HISTORICAL_BLIND_PRESENTATION_ONLY", questions=len(cards), unanswered=len(cards),
                missing_slots=missing, independent_score=None, page=page.relative_to(ROOT).as_posix(),
                page_sha256=sha256(html).hexdigest(), commitment=commitment, protocol=digest(PROTOCOL))
