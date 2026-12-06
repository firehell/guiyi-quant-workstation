"""Pinned exchange order and settlement terms for the reviewed AO timeline."""

from collections import defaultdict
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from .errors import BacktestError

POLICY = "shfe_ao_dated_execution_v1"
MARKET_ORDER_START = date(2026, 7, 6)
DELIVERY_FIRST_DAY = date(2025, 2, 5)
PRICE_RULES = (
    "https://www.shfe.com.cn/publicnotice/notice/202306/t20230606_800293.html",
    "https://www.shfe.com.cn/products/futures/metal/nonferrousmetal/ao_f/manual/202306/P020240320711871173139.pdf#page=15",
    "https://www.shfe.com.cn/upload/20211021/1634804081608.pdf#page=10",
    "https://www.shfe.com.cn/publicnotice/notice/202405/t20240522_801753.html",
    "https://www.shfe.com.cn/publicnotice/notice/202606/t20260618_832171.html",
    "https://www.shfe.com.cn/regulation/exchangerules/historicalversion/202409/t20240903_802276.html",
    "https://www.cfc108.com/zxjtqh/2025-01/14/article_2025011418261691918.shtml",
)
MONEY_FIELDS = (
    "commission_type", "open_commission", "close_commission", "close_commission_today",
    "long_margin_ratio", "short_margin_ratio",
)
PROFILE_PINS = {
    "AO2311": "226bcbf51a6b3404bf73da8e4276683ec44f0ff9709a125c08fcc260d0c55788",
    "AO2312": "d792d8c1f333448cfc2d6b7b542b15c04232c4cb2ced37e3e998bbd295a66e1e",
    "AO2401": "6d9613fde8c4de2337098f4f90d9b65ecfdb55d7130f00880c24924b857f26b5",
    "AO2402": "55ad57b0edbd4e1f0e41cbb9d2fd82bba29e612f94f820f51caba8618b46b1ee",
    "AO2403": "f03c31edf7ab1d3cc14f0207b44981cd42157a2224ac7e4ed166f600935195bc",
    "AO2404": "612552ebbe1a370edf8fc9b2bf09b0c75f37400d9fd7c584f4917d777fcc992a",
    "AO2405": "bbfca0abbd5f44dc8ea5b47cbfff091416caf6aaceed552a88414c26df62fe8e",
    "AO2406": "cb2b0f79017a41c576a2b32317d6867e132e5bb6699d31f28380ab5eb62255ed",
    "AO2407": "e301ff0d7c3ffbf8362834b9fac3982be2d0a60bfc125d73424959b16c4a8372",
    "AO2408": "06fa4eb3432f2dc488ce2ade5ddaa097015686b7b01dedca139cc12a8a96c636",
    "AO2409": "5fcdea6f3d8bf073a755c219149c7b32bb94aa3c79e82ed94fa9fc938eb5e177",
    "AO2410": "060d8e496b033dfcc4e89a19408664843c15e8181c4220c0c02c22052390a098",
    "AO2411": "ed020320adb8e17488286ed20eed5ea0b53a19589312fad63c74a772f190aedf",
    "AO2501": "e51abe840ebe68acba9ecb64f3b6c2581ab4ee9e56d61b38e784d537772db3f2",
    "AO2502": "c01c6713bacb8659991f489232450a3441ffebe90d07e5e2bfc6e612882a7829",
    "AO2505": "747db4a27ec56129c7c6284a8e78a0288478a1cf33e4955b0b65f8245525efc5",
    "AO2509": "2acbac6123f43666b3b7fdb7f0082a7431e8f4563ba893877cdd506c3e1e2cf1",
    "AO2601": "a65c37c1f0cd74e1a13eee2653bc2370d1d583b038876d6db33498532d1313a3",
    "AO2605": "3d92411e6548aaa26a694dc94e80a003a269bec32b30cdabd70245e7f2a690f5",
    "AO2609": "6ce3af069fddd34acd9b479b95ef5f3c7952fbc466e176630459bf2f34deb7cd",
    "AO2610": "65675d3fae86886b3a7149273c82b2347c89dd881ee63c833088dfb5b6cfa67b",
    "AO2701": "1b4adddcca1a6d69a23f6b64c01938a345672fe2c591a15f4eb86ccd39677945",
}


def profile_path(contract: str) -> Path | None:
    if contract in PROFILE_PINS:
        return Path(__file__).with_name("inputs") / f"shfe-{contract.lower()}-dated-timeline-20261202.json"
    return None


def order_kind(day: date) -> str:
    return "LIMIT" if day < MARKET_ORDER_START else "MARKET"


def limit_price(day, fact, *, buy):
    if fact.day != day or order_kind(day) != "LIMIT":
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
    return fact.limit_up if buy else fact.limit_down


def read_profile(contract, required, signal_frequency, verified_sessions):
    path = profile_path(contract)
    if path is None or not required or signal_frequency not in {"15m", "30m", "60m"}:
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
    if verified_sessions is None:
        raise BacktestError("BACKTEST_SESSION_UNVERIFIED")
    try:
        artifact = path.read_bytes()
    except OSError:
        raise BacktestError("PLUS_POINT_IN_TIME_TRADING_PARAMETERS_UNAVAILABLE") from None
    pin = PROFILE_PINS[contract]
    if sha256(artifact).hexdigest() != pin:
        raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
    profile = json.loads(artifact)
    if (profile["contract"] != contract or profile["policy"] != POLICY
            or profile["gross_daily_opening_cap"] is not None):
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
    dated = profile["days"]
    if any(day.isoformat() not in dated for day in required):
        raise BacktestError("PLUS_COST_PROFILE_COVERAGE_MISSING")
    durations = defaultdict(int)
    for session in verified_sessions:
        durations[session.day] += int((session.end - session.start).total_seconds() // 60)
    if any(not 0 < durations[day] <= 465 for day in required):
        raise BacktestError("BACKTEST_SESSION_UNVERIFIED")
    if any(4 * durations[day] > profile["zero_fee_messages"] for day in required):
        raise BacktestError("PLUS_ORDER_REPORT_FEE_UNVERIFIED")
    days = {day: dated[day.isoformat()] for day in sorted(set(required))}
    bounds = {}
    for day, row in days.items():
        style = order_kind(day)
        expected_minimum = 15 if (contract, day) == ("AO2502", DELIVERY_FIRST_DAY) else 1
        expected_maximum = 500 if style == "LIMIT" else 60
        lots = row["minimum_open_lots"], row["minimum_close_lots"], row["maximum_order_lots"]
        if row["order_style"] != style or lots != (expected_minimum, expected_minimum, expected_maximum):
            raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
        bounds[day] = lots
    return path, pin, days, bounds
