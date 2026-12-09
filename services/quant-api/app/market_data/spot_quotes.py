"""Daily SunSirs spot benchmarks for the Market overview."""
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import fcntl
from html.parser import HTMLParser
import json
import logging
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from app.runtime_handover import runtime_directory

_BEIJING = ZoneInfo("Asia/Shanghai")
_SOURCE = "https://www.100ppi.com/sf/"
_CACHE = runtime_directory() / "market-sunsirs-spot-quotes.json"
_SYMBOLS = {
    "铜": "cu", "螺纹钢": "rb", "锌": "zn", "铝": "al", "黄金": "au",
    "燃料油": "fu", "天然橡胶": "ru", "白银": "ag",
    "石油沥青": "bu", "热轧卷板": "hc", "镍": "ni", "纸浆": "sp",
    "PTA": "ta", "白糖": "sr",
    "棉花": "cf", "菜籽油": "oi", "菜籽油OI": "oi", "玻璃": "fg", "菜籽粕": "rm", "硅铁": "sf",
    "锰硅": "sm", "甲醇MA": "ma", "棉纱": "cy", "尿素": "ur", "纯碱": "sa",
    "烧碱": "sh",
    "棕榈油": "p", "聚氯乙烯": "v", "聚乙烯": "l", "豆一": "a", "豆粕": "m",
    "豆油": "y", "玉米": "c", "焦炭": "j", "焦煤": "jm", "铁矿石": "i",
    "鸡蛋": "jd", "聚丙烯": "pp", "乙二醇": "eg", "苯乙烯": "eb",
    "液化石油气": "pg", "生猪": "lh", "工业硅": "si",
    "碳酸锂": "lc", "多晶硅": "ps",
}
_UNITS = {"au": "元/克", "ag": "元/千克", "fg": "元/平方米", "jd": "元/公斤",
          "lh": "元/公斤", "i": "元/湿吨"}
_SPECS = {"j": "一级冶金焦", "fu": "180CST", "sh": "32%液碱"}


class _SpotTable(HTMLParser):
    def __init__(self):
        super().__init__()
        self.rows: list[list[str]] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.row = []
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
            self.row = None


def _parse_quotes(html: str, today: date) -> dict:
    table = _SpotTable()
    table.feed(html)
    published = None
    in_quotes = False
    quotes: dict[str, dict[str, str]] = {}
    for row in table.rows:
        if not row:
            continue
        text = " ".join(row)
        if "来源：生意社" in text:
            stamp = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", text)
            if stamp:
                published = date(*(int(part) for part in stamp.groups()))
        if "现货" in row and "最近合约" in row and "主力合约" in row:
            in_quotes = True
        if not in_quotes or len(row) != 8 or row[0] not in _SYMBOLS:
            continue
        name = row[0]
        symbol = _SYMBOLS[name]
        try:
            price = Decimal(row[1])
        except InvalidOperation:
            continue
        if not price.is_finite() or price <= 0:
            continue
        if published is None or published > today or symbol in quotes:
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
    with urlopen(_SOURCE, timeout=8) as response:
        raw = response.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("SunSirs spot table too large")
    try:
        html = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        html = raw.decode("gb18030")
    return _parse_quotes(html, today)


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
        today = datetime.now(_BEIJING).date()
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
        snapshot["quotes"] = {symbol: quote for symbol, quote in snapshot["quotes"].items() if symbol in active}
        if snapshot["attempted_on"] == today.isoformat():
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
