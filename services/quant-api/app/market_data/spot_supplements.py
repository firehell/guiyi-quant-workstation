"""Dated public display references outside the SunSirs table. No trading consumers."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal
from html import unescape
import fcntl
import json
import logging
import re
from urllib.request import HTTPRedirectHandler, build_opener

from app.market_data.spot_quotes import _BEIJING, _SpotTable, _save
from app.runtime_handover import runtime_directory

_CACHE = runtime_directory() / "market-spot-supplements.json"
_URLS = {
    "ap": "https://wap.21food.cn/price/market/313.html",
    "cj": "https://wap.21food.cn/price/market/127.html",
    "ao": "https://list1.mysteel.com/zhishi/yhlscj.html",
    "pk": "https://list1.mysteel.com/zhishi/huashengjiage.html",
    "ec": "https://www.sse.net.cn/index/singleIndex?indexType=scfis",
    "sc": "https://www.shpgx.com/html/xyzx.html",
}
_FOOD = {"ap": ("山东威海市农副产品批发市场", "苹果"), "cj": ("中国沧州红枣批发市场", "红枣")}
_STEEL = {"ao": ("ID00188139", "氧化铝：汇总价格：中国（日）"),
          "pk": ("ID01862248", "花生：采购价格：山东（日）")}


class _DirectOnly(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _read(url: str) -> str:
    with build_opener(_DirectOnly()).open(url, timeout=5) as response:
        raw = response.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("Oversized reference document")
    return raw.decode("utf-8-sig")


def _text(html: str) -> str:
    body = re.sub(r"<(script|style)\b.*?</\1>", "", html, flags=re.S | re.I)
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", body))).strip()


def _one(values):
    if len(values) != 1:
        raise ValueError("Missing or ambiguous reference")
    return values[0]


def _table(html):
    table = _SpotTable()
    table.feed(html)
    return table.rows


def _food(key: str, html: str):
    market, product = _FOOD[key]
    title = _one(re.findall(r"<title[^>]*>(.*?)</title>", html, re.I | re.S))
    if not _text(title).startswith(market):
        raise ValueError("Unexpected market")
    section = _one(re.findall(r"该市场产品报价行情</span></div>\s*<div[^>]*>\s*(<table\b.*?</table>)", html, re.S))
    table = _table(section)
    if not table or table[0][1:] != ["品名", "规格", "价格", "报价日期", "趋势"]:
        raise ValueError("Unexpected food table")
    rows = [(date.fromisoformat(r[4]), r[3].removesuffix("元/公斤")) for r in table[1:]
            if len(r) == 6 and r[1] == product and not r[2] and r[3].endswith("元/公斤")]
    latest = max(day for day, _ in rows)
    return latest, _one([v for day, v in rows if day == latest]), "元/公斤", market + " · " + product


def _steel(key: str, html: str):
    code, label = _STEEL[key]
    block = _one(re.findall(r'<dl class="top-today-price">(.*?)</dl>', html, re.S))
    stamp = _one(re.findall(r'<dt\b[^>]*>\s*<p>(\d{4}-\d{2}-\d{2})</p>', block))
    item = _one(re.findall(r'<li code="' + code + r'">(.*?)</li>', block, re.S))
    name, price = _one(re.findall(
        r'<strong class="price-name">([^<]+)</strong>\s*<span class="today-price">([^<]+)</span>', item,
    ))
    if name != label:
        raise ValueError("Unexpected price series")
    return date.fromisoformat(stamp), price, "元/吨", label + " · 指数页标注日"


def _freight(html: str):
    if "上海出口集装箱结算运价指数" not in _text(html):
        raise ValueError("Unexpected freight index")
    rows = _table(html)
    index = _one([i for i, r in enumerate(rows) if len(r) == 4 and r[:2] == ["航线", "单位"]
                  and re.fullmatch(r"本期\d{4}-\d{2}-\d{2}", r[2])])
    row = rows[index + 1]
    if len(row) != 4 or row[:2] != ["欧洲航线（基本港）Europe (Base port)", "点"]:
        raise ValueError("Unexpected route")
    return date.fromisoformat(rows[index][2][2:]), row[2], "点", "SCFIS 欧洲航线（基本港）"


def _oil(html: str, today: date):
    # Only the known publisher and a numeric article path are allowed.
    links = re.findall(r'href="/html/xyzx/(\d{8})/(\d{1,9})\.html"[^>]*>[^<]*中国原油综合进口到岸价格指数为', html)
    stamp, number = max(links)
    publication = datetime.strptime(stamp, "%Y%m%d").date()
    if not today - timedelta(days=21) <= publication <= today:
        raise ValueError("Unexpected bulletin date")
    article = _text(_read(f"https://www.shpgx.com/html/xyzx/{stamp}/{number}.html"))
    if f"时间：{publication}" not in article or "来源：上海石油天然气交易中心" not in article:
        raise ValueError("Unexpected bulletin")
    month, day, price = _one(re.findall(
        r"现货市场，(\d{1,2})月(\d{1,2})日，[^。]{0,100}?阿曼原油价格([\d.]+)美元/桶", article,
    ))
    observed = date(publication.year - int(int(month) > publication.month), int(month), int(day))
    if not publication - timedelta(days=14) <= observed <= publication:
        raise ValueError("Unexpected Oman spot date")
    return observed, price, "美元/桶", "阿曼原油现货 · 周报参考"


def _fetch(key, today):
    try:
        html = _read(_URLS[key])
        if key in _FOOD:
            result = _food(key, html)
        elif key in _STEEL:
            result = _steel(key, html)
        elif key == "ec":
            result = _freight(html)
        else:
            result = _oil(html, today)
        day, raw, unit, name = result
        if (not today - timedelta(days=31) <= day <= today
                or not re.fullmatch(r"\d{1,9}(?:\.\d{1,6})?", raw) or Decimal(raw) <= 0):
            raise ValueError("Invalid spot reference")
        return dict(price=raw, date=day.isoformat(), unit=unit, instrument=name, source="supplement", code=key)
    except Exception:
        logging.getLogger(__name__).warning("SPOT_REFERENCE_UNAVAILABLE_%s", key)
        return None


def supplementary_quotes() -> dict:
    _CACHE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _CACHE.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        now = datetime.now(_BEIJING)
        today = now.date()
        phase = f"{today}-{int(now.hour >= 17)}"
        pending = set(_URLS)
        retry = False
        try:
            state = json.loads(_CACHE.read_text(encoding="utf-8"))
            quotes = {k: v for k, v in state["quotes"].items() if k in _URLS and v["code"] == k
                      and today - timedelta(days=31) <= date.fromisoformat(v["date"]) <= today}
            if state.get("phase") == phase:
                pending = set(state.get("failed", set(_URLS) - quotes.keys())) & _URLS.keys()
                if not pending or now.timestamp() < state.get("retry_after", 0):
                    return quotes
                retry = True
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            quotes = {}
            pending = set(_URLS)
        snapshot = {"phase": phase, "quotes": quotes, "failed": []}
        _save(_CACHE, snapshot)
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = {k: pool.submit(_fetch, k, today) for k in sorted(pending)}
            for key, job in jobs.items():
                quote = job.result()
                if quote and quote["date"] >= quotes.get(key, {}).get("date", ""):
                    quotes[key] = quote
                elif not quote and not retry:
                    snapshot["failed"].append(key)
        snapshot["retry_after"] = now.timestamp() + 120
        _save(_CACHE, snapshot)
        return quotes
