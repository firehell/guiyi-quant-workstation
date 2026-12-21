"""Display-only daily spot benchmarks for the Market overview."""
from datetime import date, datetime, timedelta
from threading import Lock
from decimal import Decimal, InvalidOperation
import fcntl
from html.parser import HTMLParser
import json
import logging
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
import subprocess
import os
from zoneinfo import ZoneInfo

from app.core.env import PROJECT_ROOT

from app.runtime_handover import runtime_directory

_BEIJING = ZoneInfo("Asia/Shanghai")
_CACHE = runtime_directory() / "market-sunsirs-spot-quotes.json"
_SYMBOLS = {
    "铜": "cu", "螺纹钢": "rb", "锌": "zn", "铝": "al", "黄金": "au",
    "燃料油": "fu", "天然橡胶": "ru", "白银": "ag",
    "镍": "ni", "纸浆": "sp",
    "PTA": "ta", "白糖": "sr",
    "棉花": "cf", "菜籽油": "oi", "菜籽油OI": "oi", "玻璃": "fg",
    "锰硅": "sm", "甲醇MA": "ma", "棉纱": "cy", "尿素": "ur", "纯碱": "sa",
    "烧碱": "sh",
    "棕榈油": "p", "聚氯乙烯": "v", "豆一": "a", "豆粕": "m",
    "玉米": "c", "焦炭": "j", "焦煤": "jm", "铁矿石": "i",
    "鸡蛋": "jd", "聚丙烯": "pp", "乙二醇": "eg", "苯乙烯": "eb",
    "生猪": "lh", "工业硅": "si",
    "碳酸锂": "lc", "多晶硅": "ps",
}
_UNITS = {"au": "元/克", "ag": "元/千克", "fg": "元/平方米", "jd": "元/公斤",
          "lh": "元/公斤", "i": "元/湿吨"}
_SPECS = {"j": "一级冶金焦", "fu": "180CST", "sh": "32%液碱"}


class _SpotTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows: list[list[str]] = []
        self.parents: list[tuple[list[str], list[str] | None]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            if self.row is not None:
                self.parents.append((self.row, self.cell))
            self.row, self.cell = [], None
        elif tag in {"td", "th"} and self.row is not None:
            self.cell = []

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)

    def handle_endtag(self, tag):
        if tag in {"td", "th"} and self.row is not None and self.cell is not None:
            self.row.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and self.row is not None:
            self.rows.append(self.row)
            self.row, self.cell = self.parents.pop() if self.parents else (None, None)


def _parse_quotes(html: str, today: date) -> dict:
    table = _SpotTable()
    table.feed(html)
    published = None
    clock = None
    in_quotes = False
    entries = []
    for row in table.rows:
        if not row:
            continue
        text = " ".join(row)
        if "来源：生意社" in text:
            stamp = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", text)
            if stamp:
                if published is not None:
                    raise ValueError("Ambiguous SunSirs publication")
                published = date(*(int(part) for part in stamp.groups()))
                clock = re.search(r"\b(?:[01]\d|2[0-3]):[0-5]\d\b", text)
        if "现货" in row and "最近合约" in row and "主力合约" in row:
            if in_quotes or row[:2] != ["商品", "现货"] or published is None:
                raise ValueError("Unexpected SunSirs columns")
            in_quotes = True
        if not in_quotes or len(row) != 8 or row[0] not in _SYMBOLS:
            continue
        if published is None or published > today:
            raise ValueError("Invalid SunSirs publication date")
        entries.append((row[0], row[1]))
    if published is None:
        raise ValueError("Missing SunSirs publication")
    quotes = _benchmarks(entries, published)
    if clock:
        for quote in quotes.values():
            quote["published"] = clock.group()
    return quotes


def _benchmarks(entries, published: date) -> dict:
    quotes: dict[str, dict[str, str]] = {}
    for name, value in entries:
        if name not in _SYMBOLS or not re.fullmatch(r"[0-9]{1,10}(?:[.][0-9]{1,8})?", value):
            continue
        symbol = _SYMBOLS[name]
        try:
            price = Decimal(value)
        except InvalidOperation:
            continue
        if not price.is_finite() or price <= 0:
            continue
        if symbol in quotes:
            raise ValueError("Invalid SunSirs spot table")
        quotes[symbol] = {
            "price": format(price, "f"), "date": published.isoformat(),
            "unit": _UNITS.get(symbol, "元/吨"),
            "instrument": f"{name}（{_SPECS[symbol]}）" if symbol in _SPECS else name,
        }
    if not quotes:
        raise ValueError("SunSirs spot table unavailable")
    return quotes


def _query(today: date) -> dict:
    # A plain HTTP response may only contain the page bootstrap.
    script = PROJECT_ROOT / "apps/quant-web/scripts/readSunSirs.mjs"
    result = subprocess.run(
        ["/opt/homebrew/bin/node", str(script)], cwd=script.parent,
        env={k: os.environ[k] for k in ("HOME", "PATH", "TMPDIR", "LANG") if k in os.environ},
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=26, check=True,
    )
    quotes = _parse_quotes(result.stdout.decode("utf-8"), today)
    # The nested spread tables must not displace product/spot columns.
    if not {"cu", "ta", "m", "si"} <= quotes.keys():
        raise ValueError("Incomplete SunSirs exchange sections")
    return quotes


def _save(path: Path, snapshot: dict) -> None:
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
        try:
            json.dump(snapshot, file, ensure_ascii=False)
            file.flush()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def daily_spot_quotes() -> dict:
    from app.market_data.operational_universe import load_active_products

    active = set(load_active_products())
    _CACHE.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with _CACHE.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        now = datetime.now(_BEIJING)
        today = now.date()
        try:
            snapshot = json.loads(_CACHE.read_text(encoding="utf-8"))
            if (not isinstance(snapshot, dict)
                    or not isinstance(snapshot.get("quotes"), dict)
                    or not all(isinstance(quote, dict) and isinstance(quote.get("date"), str)
                               for quote in snapshot["quotes"].values())
                    or "attempted_on" not in snapshot):
                raise ValueError("MARKET_SPOT_QUOTE_CACHE_INVALID")
        except (FileNotFoundError, ValueError):
            snapshot = {"attempted_on": None, "quotes": {}}
        snapshot["quotes"] = {
            symbol: quote for symbol, quote in snapshot["quotes"].items()
            if symbol in active and isinstance(quote.get("instrument"), str)
            and _SYMBOLS.get(quote["instrument"].split("（")[0]) == symbol
            and quote["date"] <= today.isoformat()
        }
        # Save the single daily attempt for the afternoon publication.
        if (now.hour, now.minute) < (16, 30) or snapshot["attempted_on"] == today.isoformat():
            return snapshot["quotes"]

        # Claim the day before contacting the provider, including across restarts.
        snapshot["attempted_on"] = today.isoformat()
        _save(_CACHE, snapshot)
        try:
            latest = _query(today)
        except Exception:
            logging.getLogger(__name__).warning("MARKET_SPOT_QUOTE_REFRESH_FAILED")
            return snapshot["quotes"]
        for symbol, quote in latest.items():
            if symbol in active and quote["date"] >= snapshot["quotes"].get(symbol, {}).get("date", ""):
                snapshot["quotes"][symbol] = quote
        _save(_CACHE, snapshot)
        return snapshot["quotes"]


# Fixed universe and once per Beijing session phase per API process. These are
# reference prices, never historical bars, settlement prices or trading inputs.
_RQ_METALS = {"AU9999.SGEX": ("au", "上海金午盘基准价", "元/克"),
              "AG9999.SGEX": ("ag", "上海银午盘基准价", "元/千克")}
_RQ_INDICES = {"000905.XSHG": ("ic", "中证500收盘", "点"),
               "000852.XSHG": ("im", "中证1000收盘", "点")}
_rq_lock = Lock()
_rq_phase: tuple[date, int] | None = None
_rq_cache: dict[str, dict[str, str]] = {}


def _reference_rows(frame, instruments, field, through):
    result = {}
    if frame is None:
        return result
    if list(frame.index.names) != ["order_book_id", "date"] or not frame.index.is_unique:
        raise ValueError("REFERENCE_IDENTITY_INVALID")
    for (code, stamp), value in frame[field].items():
        symbol, name, unit = instruments[code]
        day = stamp.date()
        if day > through or value is None:
            continue
        price = Decimal(str(value))
        if not price.is_finite() or price <= 0:
            continue
        if symbol not in result or result[symbol]["date"] < day.isoformat():
            result[symbol] = dict(price=format(price, "f"), date=day.isoformat(),
                                  unit=unit, instrument=f"{name} · {code}", source="rqdata", code=code)
    return result


def rq_reference_quotes() -> dict:
    from app.market_data.rqdata_adapter import RQDataClient

    global _rq_phase
    with _rq_lock:
        now = datetime.now(_BEIJING)
        today = now.date()
        # Exclude intraday provisional closes. Recheck after publication.
        minute = now.hour * 60 + now.minute
        phase = (today, sum(minute >= t for t in (15 * 60 + 15, 18 * 60)))
        if phase != _rq_phase:
            _rq_phase = phase
            through = today if phase[1] else today - timedelta(days=1)
            start = through - timedelta(days=14)
            try:
                api = RQDataClient().api
            except Exception:
                logging.getLogger(__name__).warning("SPOT_REFERENCE_CLIENT_UNAVAILABLE")
                return dict(_rq_cache)
            for instruments, field in ((_RQ_METALS, "noon"), (_RQ_INDICES, "close")):
                try:
                    if field == "noon":
                        frame = api.get_spot_benchmark_price(list(instruments), start, through)
                    else:
                        frame = api.get_price(list(instruments), start_date=start, end_date=through,
                                              frequency="1d", fields=["close"], adjust_type="none")
                    _rq_cache.update(_reference_rows(frame, instruments, field, through))
                except Exception:
                    logging.getLogger(__name__).warning("SPOT_REFERENCE_READ_FAILED_%s", field)
        return dict(_rq_cache)
