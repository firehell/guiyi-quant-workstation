"""As-observed execution facts for HTDY and the isolated HTDY + JM trial.

The two metal legs use a price-capped limit order, as in htdy_portfolio_native.
CZCE legs use market orders. No credentials, external orders or historical fee
fallback. A fact can only be used after its receipt under the exact day/contract.
"""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
import math
from urllib.error import HTTPError
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from zoneinfo import ZoneInfo
from urllib.request import HTTPRedirectHandler, build_opener
from xml.etree import ElementTree
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.backtest_center.native_products import GUIDED_PRODUCTS
from app.backtest_center.plus_costs import (
    _minimum_order_bounds,
    _verify_czce_daily_limits,
    CZCE_DATED_DAILY_LIMIT,
)
from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_data.catalog import MarketCatalog
from app.market_data.market_data_service import MarketDataService
from app.market_data.rqdata_adapter import RQDataClient, _records, _row_date
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import load_private_execution_settings
from app.runtime_handover import runtime_directory
from guiyi_quant.htdy_paper import FOUR_CAPS, product, require
from guiyi_quant.htdy_paper.session import Terms
from guiyi_quant.paper import FeeSchedule
from scripts.research.subing_fact_capture import instrument_payload
from scripts.research.subing_model_facts import (
    FIELDS,
    PRICE_FIELDS,
    public_value,
    snapshot_daily,
)

VERSION = "htdy_forward_terms_v2"
AS_OF = "htdy_local_minimum_czce_pending_v1"
FOUR_AS_OF = "htdy_four644_czce_pending_v1"
AS_OF_CONTRACTS = {"PK2703", "UR2703"}
CONTROLS = ("OI2705", "TA2703")
FEE_POLICY = "rqdata_observed_simulation_fee_v1"
FEE_SOURCE = "futures.get_commission_margin"
FEE_KEYS = [
    "commission_type",
    "open_commission_ratio",
    "close_commission_ratio",
    "close_commission_today_ratio",
]
CST = ZoneInfo("Asia/Shanghai")
PARAMS = [*FIELDS, "min_order_quantity", "max_order_quantity"]
DAY_SLOTS = (900, 905, 930, 1030, 1330, 1430)
MARGIN_START = 1835
SETTLE_SLOTS = (1505, 1530, 1600, 1700, MARGIN_START, 1900, 2000, 2030)
# 上期发〔2026〕242号，2026-07-06起。研究的限价腿不使用市价单的60手上限。
SHFE_LIMIT = "https://www.shfe.com.cn/publicnotice/notice/202606/t20260618_832171.html"
# 焦煤期货业务细则第十一条、大商所发〔2025〕311号和〔2024〕337号。
# Per-order quantity, daily gross opening and order messages are different limits.
JM_RULE = {
    "order": "https://www.btqh.com/index.php?a=show&c=index&catid=26&id=17573&m=content",
    "daily": "https://www.gjqh.com.cn/ws-2003417-c0002_54-cn/news_82782.shtml",
    "messages": "https://jrqh.com.cn/detail/8635",
    "maximum_per_order": 1000,
    "daily_open": 2000,
    "zero_fee_messages": 4000,
}
# 郑商所各品种期货业务细则第七条。以当日通用下限和指令下限中较高者开仓。
CZCE_MARKET = {
    "oi": "https://www.czce.com.cn/cn/uploadfile/2024/02/07/20240207144928864.pdf",
    "ta": "https://www.czce.com.cn/cn/uploadfile/2024/11/19/20241119163530748.pdf",
    "ur": "https://www.czce.com.cn/cn/uploadfile/2024/02/07/20240207112158603.pdf",
    "pk": "https://www.czce.com.cn/cn/content_file/flfg/zcjywgz/lsbb/2026/1/2590b6b2be434b44ba238cb9cd20bab5.pdf",
}


def _clock():
    return datetime.now(UTC)


def _slot(day, now):
    require(type(day) is date and now.utcoffset() is not None, "PAPER_TERMS_CLOCK")
    local = now.astimezone(CST)
    hm = local.hour * 100 + local.minute
    if local.date() < day or (local.date() == day and hm < 900):
        return "trading", "night1" if 2100 <= hm < 2200 else "night2"
    available = [
        n for n in (*DAY_SLOTS, *SETTLE_SLOTS) if n <= hm or local.date() > day
    ]
    mark = max(available)
    if hm >= 1500 and mark < 1505:
        return "closed", "closed"
    return ("settlement" if mark >= 1505 else "trading"), str(mark)


def _folder(root, day, *, create=False):
    root = Path(root)
    require(
        type(day) is date and root.is_absolute() and root == root.resolve(),
        "PAPER_TERMS_PATH",
    )
    folder = root / day.isoformat()
    for path in (root, folder):
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        require(
            path.resolve() == path
            and path.is_dir()
            and not path.stat().st_mode & 0o077
            and path.stat().st_uid == os.getuid(),
            "PAPER_TERMS_PATH",
        )
    return folder


def _digest(data):
    return sha256(
        json.dumps(
            data, allow_nan=False, sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def _publish(path, data):
    """Commit one complete file. Never replace an existing observation."""
    raw = json.dumps(
        dict(payload=data, sha256=_digest(data)), allow_nan=False, sort_keys=True
    )
    with NamedTemporaryFile("w", dir=path.parent) as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
        os.link(f.name, path)


def _read(path):
    require(
        path.is_file()
        and not path.is_symlink()
        and path.stat().st_size < 65536
        and path.stat().st_uid == os.getuid()
        and not path.stat().st_mode & 0o077,
        "PAPER_TERMS_FILE",
    )
    envelope = json.loads(path.read_bytes())
    payload = envelope["payload"]
    require(envelope["sha256"] == _digest(payload), "PAPER_TERMS_DIGEST")
    return payload


def _bounds(c, day, values):
    p = product(c)
    minimum = D(values["min_order_quantity"])
    require(
        minimum.is_finite() and minimum > 0 and minimum == minimum.to_integral_value(),
        "PAPER_MINIMUM_INVALID",
    )
    upper = values["max_order_quantity"]
    if upper is not None:
        value = D(upper)
        require(
            value.is_finite()
            and value == value.to_integral_value()
            and value >= minimum,
            "PAPER_MAXIMUM_INVALID",
        )
    # This is the deployment's first session, not a legal effective date.
    require(day >= date(2026, 12, 17), "PAPER_ORDER_RULES_UNPROVEN")
    if p in ("al", "zn"):
        require(minimum == 1 and upper is not None, "PAPER_LIMIT_ORDER_UNPROVEN")
        return 1, 500, SHFE_LIMIT
    if p == "eb":
        # Frozen local MarketOrder model, with the observed physical contract minimum.
        require(day >= date(2026, 12, 21) and minimum <= 1000, "PAPER_EB_RULES_UNPROVEN")
        return int(minimum), 1000, "htdy_four_eb_market_v1"
    if p == "jm":
        require(
            day >= date(2026, 12, 21) and c not in ("JM2509", "JM2601")
            and minimum == 1 and upper is not None,
            "PAPER_JM_RULES_UNPROVEN",
        )
        return 1, JM_RULE["maximum_per_order"], JM_RULE.copy()
    # The provider's generic maximum may be absent or a daily quantity, not
    # the maximum size of a single CZCE market order.
    # This version reviewed the four initial CZCE contracts. Additional
    # instruments need verified applicable rules before use, even at rollover.
    require(
        c in {"TA2703", "OI2705", "UR2703", "PK2703"}, "PAPER_MARKET_RULES_UNPROVEN"
    )
    order = dict(
        contracts=[c],
        order_type="MarketOrder",
        minimum_per_order="1",
        maximum_per_order="200",
        # Single observed day passed to the historical bounds validator.
        # These fields do not claim any exchange expiration or publication.
        effective_trading_date=str(day),
        valid_through_sample_trading_date=str(day),
    )
    lower, _, maximum = _minimum_order_bounds(values, order, c, day)
    return lower, maximum, CZCE_MARKET[p]


def _terms(data, *, exit_only=False):
    require(data.get("exit_only", False) is exit_only, "PAPER_ROLL_SCOPE")
    contract, day = data["contract"], date.fromisoformat(data["day"])
    p = product(contract)
    values = data["parameters"]
    require(values.get("min_order_quantity") is not None, "PAPER_MINIMUM_MISSING")
    lo, hi, rule = _bounds(contract, day, values)
    require(rule == data["rule"], "PAPER_ORDER_RULES_UNPROVEN")
    require(
        data["order_book_id"] == contract and data["date"] == str(day),
        "PAPER_PARAMETER_DRIFT",
    )
    snapshot = data["observed_fees"]
    require(
        data["fee_policy"] == FEE_POLICY
        and snapshot["source"] == FEE_SOURCE
        and snapshot["raw"]["order_book_id"] == contract
        and datetime.fromisoformat(snapshot["capture_at"])
        <= datetime.fromisoformat(data["known"]),
        "PAPER_FEE_SOURCE_INVALID",
    )
    require(
        type(data["opening_slots"]) is int and data["opening_slots"] > 0,
        "PAPER_OPENING_SLOTS_MISSING",
    )
    if p == "jm":
        # One submission and up to two cancellations per minute, including exits.
        require(3 * data["opening_slots"] <= rule["zero_fee_messages"],
                "PAPER_JM_REPORT_LIMIT_UNPROVEN")
    for key, field in zip(FIELDS[2:], FEE_KEYS, strict=True):
        prior = values[key]
        raw = snapshot["raw"][field]
        if prior is not None and raw is not None:
            require(
                prior == raw if field == "commission_type" else D(prior) == D(raw),
                "PAPER_CURRENT_FEE_CONFLICT",
            )
    if exit_only:
        # The order can only liquidate an existing physical lot.
        require(data.get("exit_only") is True, "PAPER_ROLL_SCOPE")
    elif p == "jm":
        # V5 admits one opening of exactly four lots per signal, at most
        # one per physical minute. Keep an additional slot for a carried intent.
        require(
            4 * data["opening_slots"]
            <= min(D(values["max_order_quantity"]), rule["daily_open"]),
            "PAPER_DAILY_OPEN_LIMIT_INSUFFICIENT",
        )
    elif values["max_order_quantity"] is not None:
        require(
            D(values["max_order_quantity"]) >= lo * data["opening_slots"],
            "PAPER_DAILY_OPEN_LIMIT_INSUFFICIENT",
        )
    elif p == "eb":
        # An explicit null in the feed is the native study's EB scenario. It is
        # not evidence of an unlimited exchange allowance or an absent field.
        require("max_order_quantity" in values and data["opening_slots"] <= 10
                and not data.get("opening_limit_evidence"), "PAPER_EB_RULES_UNPROVEN")
    elif (data.get("opening_limit_evidence") or {}).get("source") in (AS_OF, FOUR_AS_OF):
        _verify_pending(data, lo)
    else:
        require(data.get("opening_limit_evidence"), "PAPER_DAILY_OPEN_LIMIT_MISSING")
        _verify_czce_daily_limits(
            contract,
            {day: values},
            data["opening_limit_evidence"],
            data["opening_slots"],
            {day: (lo, 1, hi)},
        )
    values = dict(zip(FIELDS[2:], (snapshot["raw"][k] for k in FEE_KEYS))) | {
        k: values[k] for k in FIELDS[:2]
    }
    require(
        all(values.get(k) is not None for k in FIELDS[2:]), "PAPER_CURRENT_FEES_MISSING"
    )
    kind = values["commission_type"]
    require(kind in ("by_volume", "by_money"), "PAPER_FEE_TYPE_INVALID")
    require(all(values.get(k) is not None for k in FIELDS[:2]), "PAPER_MARGIN_MISSING")
    margin = D(values["long_margin_ratio"])
    require(margin == D(values["short_margin_ratio"]), "PAPER_SIDE_MARGIN_DIFFERENCE")
    spec = GUIDED_PRODUCTS[p]
    tick, multiplier = D(data["tick_size"]), D(data["contract_multiplier"])
    require(
        tick == spec.tick and multiplier == spec.multiplier, "PAPER_INSTRUMENT_DRIFT"
    )
    known = datetime.fromisoformat(data["known"])
    require(datetime.fromisoformat(data["quote_at"]) <= known, "PAPER_QUOTE_CLOCK")
    policy = (data.get("opening_limit_evidence") or {}).get("source")
    source = (policy if policy in (AS_OF, FOUR_AS_OF) else VERSION) + ":" + _digest(data)
    parts = []
    for key in FIELDS[3:]:
        amount = D(values[key])
        parts.extend((amount, D(0)) if kind == "by_money" else (D(0), amount))
    fees = FeeSchedule(*parts, FEE_POLICY + ":" + _digest(snapshot))
    return Terms(
        contract,
        day,
        known,
        source,
        lo,
        hi,
        tick,
        multiplier,
        margin,
        D(data["limit_down"]),
        D(data["limit_up"]),
        fees,
    )


def _load(root, day, contract, now, kind):
    product(contract)
    path = _folder(root, day) / f"{contract}-{kind}.json"
    require(
        path.exists(),
        {
            "settlement": "PAPER_SETTLEMENT_MISSING",
            "margin": "PAPER_SETTLEMENT_MARGIN_MISSING",
        }.get(kind, "PAPER_TERMS_MISSING"),
    )
    data = _read(path)
    require(
        data["version"] == VERSION
        and data["day"] == str(day)
        and data["contract"] == contract
        and data["kind"] == kind,
        "PAPER_TERMS_IDENTITY",
    )
    require(
        now.utcoffset() is not None and datetime.fromisoformat(data["known"]) <= now,
        "PAPER_TERMS_NOT_KNOWN",
    )
    return data


def _code(exc):
    code = str(exc) if isinstance(exc, ValueError) else ""
    return (
        code
        if re.fullmatch(r"PAPER_[A-Z_]+", code)
        else "PAPER_EXECUTION_FACTS_UNAVAILABLE"
    )


def load_terms(root: Path, day: date, contract: str, now: datetime) -> Terms:
    try:
        return _terms(_load(root, day, contract, now, "trading"))
    except Exception as exc:
        raise ValueError(_code(exc)) from None


def load_four_terms(root, day, contract, now):
    """Bound total possible openings including a carried intent at the dynamic cap."""
    data = _load(root, day, contract, now, "trading")
    terms = _terms(data)
    cap = FOUR_CAPS[product(contract)] if terms.minimum == 1 else terms.minimum
    daily = data["parameters"]["max_order_quantity"]
    if (data.get("opening_limit_evidence") or {}).get("source") in (AS_OF, FOUR_AS_OF):
        require(data["opening_limit_evidence"]["source"] == FOUR_AS_OF
                and cap * data["opening_slots"] <= 24, "PAPER_CZCE_PENDING_UNPROVEN")
    if daily is not None:
        require(D(daily) >= data["opening_slots"] * cap, "PAPER_DAILY_OPEN_LIMIT_INSUFFICIENT")
    return terms


def load_previous_settlement(root: Path, day: date, contract: str, now: datetime) -> D:
    """Previous settlement on the same physical quote that proved today's limits."""
    try:
        data = _load(root, day, contract, now, "trading")
        terms = _terms(data)
        value = D(data["prev_settlement"])
        require(value.is_finite() and terms.limit_down <= value <= terms.limit_up,
                "PAPER_PREVIOUS_SETTLEMENT_INVALID")
        return value
    except Exception as exc:
        raise ValueError(_code(exc)) from None


def load_settlement(root: Path, day: date, contract: str, now: datetime) -> D:
    try:
        value = D(_load(root, day, contract, now, "settlement")["settlement"])
        require(value.is_finite() and value > 0, "PAPER_SETTLEMENT_MISSING")
        return value
    except Exception as exc:
        raise ValueError(_code(exc)) from None


def load_settlement_margin(
    root: Path, day: date, contract: str, now: datetime, signed: int
) -> D:
    """Use the succeeding session's side-specific rate at prior close settlement."""
    try:
        require(type(signed) is int and signed != 0, "PAPER_SETTLEMENT_SIDE")
        data = _load(root, day, contract, now, "margin")
        require(
            date.fromisoformat(data["successor"]) > day, "PAPER_SETTLEMENT_SUCCESSOR"
        )
        rate = D(data["long_margin_ratio" if signed > 0 else "short_margin_ratio"])
        require(rate.is_finite() and 0 < rate <= 1, "PAPER_SETTLEMENT_MARGIN_INVALID")
        return rate
    except Exception as exc:
        raise ValueError(_code(exc)) from None


def _next_session(calendar, day):
    # Require calendar coverage through the first subsequent trading day.
    expected = day
    for current, is_open in calendar:
        require(
            current == expected and (current != day or is_open),
            "PAPER_SETTLEMENT_CALENDAR",
        )
        if current > day and is_open:
            return current
        expected += timedelta(days=1)
    raise ValueError("PAPER_SETTLEMENT_CALENDAR")


def _metadata(settings, day, contracts, *, successors=False, previous=False):
    engine = create_engine(
        normalize_database_url(settings["DATABASE_URL"]),
        connect_args={"connect_timeout": 5},
    )
    try:
        with (
            Session(engine, autoflush=False) as db,
            readonly_transaction(db, timeout_seconds=8),
        ):
            root = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
            catalog = MarketCatalog(db, root)
            mds = MarketDataService(catalog, CanonicalMonthlyStore(root))
            windows = {}
            for p, c in contracts.items():
                maps = catalog.main_map(p, day, day)
                require(
                    len(maps) == 1 and maps[0].contract.upper() == c,
                    "PAPER_MAPPING_CHANGED",
                )
                if previous:
                    windows[p] = mds.previous_trading_day(p, day)
                    continue
                if successors:
                    windows[p] = _next_session(
                        catalog.calendar_days(p, day, day + timedelta(days=30)), day
                    )
                    continue
                windows[p] = mds.session_windows(symbol=p, trading_day=day)
                require(windows[p], "PAPER_SESSION_MISSING")
            return windows
    finally:
        engine.dispose()


def _observed_fees(client, contracts):
    rows = _records(
        client.api.futures.get_commission_margin(order_book_ids=sorted(contracts))
    )
    received = _clock().isoformat()
    result = {}
    for row in rows:
        c = row["order_book_id"]
        require(c in contracts and c not in result, "PAPER_FEE_SCOPE")
        result[c] = dict(
            source=FEE_SOURCE,
            capture_at=received,
            raw={k: public_value(row.get(k)) for k in ("order_book_id", *FEE_KEYS)},
        )
    return result


def _trading(client, c, day, windows, params, audit, observed, bounds_proof):
    require(
        windows[0].start <= _clock() < windows[-1].end, "PAPER_OUTSIDE_DAY_ENVELOPE"
    )
    spec = instrument_payload(client.api.instruments(c), c)
    quote = client.api.current_snapshot(c)
    audit["quote"] = {
        k: public_value(getattr(quote, k, None))
        for k in ("order_book_id", "datetime", "trading_date", *PRICE_FIELDS)
    }
    limits, when = snapshot_daily(quote, c, day, windows, _clock(), spec["tick_size"])
    found = [r for r in params if r.get("order_book_id") == c]
    require(
        len(found) == 1 and _row_date(found[0]) == day,
        "PAPER_CURRENT_PARAMETERS_MISSING",
    )
    require("max_order_quantity" in found[0], "PAPER_DAILY_OPEN_LIMIT_FIELD_MISSING")
    values = {k: public_value(found[0].get(k)) for k in PARAMS}
    if values["max_order_quantity"] is None:
        raw = found[0]["max_order_quantity"]
        require(
            raw is None or (isinstance(raw, float) and math.isnan(raw)),
            "PAPER_MAXIMUM_INVALID",
        )
    audit["parameters"] = values
    rule = (
        _bounds(c, day, values)[2]
        if values.get("min_order_quantity") is not None
        else None
    )
    require(observed, "PAPER_CURRENT_FEES_MISSING")
    require(
        windows[0].start
        <= datetime.fromisoformat(observed["capture_at"])
        < windows[-1].end,
        "PAPER_FEE_CLOCK",
    )
    audit["observed_fees"] = observed
    minutes = {"zn": 5, "jm": 1}.get(product(c), 60)
    # One possible deferred opening plus each completed bucket including session tails.
    slots = 1 + sum(
        (int((w.end - w.start).total_seconds() // 60) + minutes - 1) // minutes
        for w in windows
    )
    data = dict(
        version=VERSION,
        kind="trading",
        observed_fees=observed,
        opening_slots=slots,
        opening_limit_evidence=bounds_proof,
        fee_policy=FEE_POLICY,
        contract=c,
        day=str(day),
        known=_clock().isoformat(),
        **spec,
        parameters=values,
        rule=rule,
        quote_at=when,
        **limits,
    )
    return data


def _settlement(client, c, day, windows):
    require(_clock() >= windows[-1].end, "PAPER_SETTLEMENT_PENDING")
    rows = _records(client.exchange_daily(c, day, day))
    require(
        len(rows) == 1
        and rows[0].get("order_book_id") == c
        and _row_date(rows[0]) == day,
        "PAPER_SETTLEMENT_MISSING",
    )
    value = D(str(rows[0].get("settlement") or 0))
    require(value.is_finite() and value > 0, "PAPER_SETTLEMENT_MISSING")
    return dict(
        version=VERSION,
        kind="settlement",
        contract=c,
        day=str(day),
        known=_clock().isoformat(),
        settlement=str(value),
    )


def _margin(client, c, day, successor):
    values = _records(
        client.api.futures.get_trading_parameters(
            c, start_date=str(successor), end_date=str(successor), fields=FIELDS[:2]
        )
    )
    require(
        len(values) == 1
        and values[0].get("order_book_id") == c
        and _row_date(values[0]) == successor,
        "PAPER_SETTLEMENT_MARGIN_MISSING",
    )
    rates = {k: public_value(values[0].get(k)) for k in FIELDS[:2]}
    require(
        all(v is not None and 0 < D(v) <= 1 for v in rates.values()),
        "PAPER_SETTLEMENT_MARGIN_INVALID",
    )
    return dict(
        version=VERSION,
        kind="margin",
        contract=c,
        day=str(day),
        successor=str(successor),
        known=_clock().isoformat(),
        **rates,
    )


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _czce_read(url):
    with build_opener(_NoRedirect()).open(url, timeout=3) as response:
        require(response.status == 200 and response.geturl() == url, "PAPER_CZCE_URL")
        raw = response.read(1_000_001)
        require(0 < len(raw) <= 1_000_000 and b"<!" not in raw, "PAPER_CZCE_SIZE")
        return raw


def _urls(day):
    base = f"https://www.czce.com.cn/cn/DFSStaticFiles/Future/{day:%Y}/{day:%Y%m%d}/FutureData"
    return [base + "ClearParams.txt", base + "ReferenceData.xml"]


def _fetch(url):
    try:
        return "OK", _czce_read(url)
    except HTTPError as exc:
        return f"HTTP_{exc.code}", None
    except Exception as exc:
        return _code(exc), None


def _clear_proofs(day, contracts, audit=None, *, include_numeric=False):
    # Exactly two public documents per slot across all missing CZCE contracts.
    if not contracts:
        return {}
    urls = _urls(day)
    info = {} if audit is None else audit.setdefault(str(day), {})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(_fetch, urls))
    info["responses"] = [code for code, _ in responses]
    clearing, reference = (raw for _, raw in responses)
    if not clearing or not reference:
        return {}
    try:
        title, columns, *lines = clearing.decode("utf-8-sig").splitlines()
        require(
            title.strip() == f"郑州商品交易所期货结算参数表({day})"
            and columns.startswith("合约代码|")
            and columns.endswith("|交易限额"),
            "PAPER_CZCE_DATE",
        )
        contracts_xml = ElementTree.fromstring(reference)
        require(contracts_xml.tag == "Contracts", "PAPER_CZCE_REFERENCE")
    except Exception as exc:
        info["error"] = _code(exc)
        return {}
    proofs = {}
    for c in contracts:
        p = product(c).upper()
        key = p + c[-3:]
        rows = [line.split("|") for line in lines if line.split("|")[0].strip() == key]
        nodes = contracts_xml.findall(f"Contract[CtrCd='{key}']")
        if len(rows) != 1 or len(nodes) != 1 or len(rows[0]) != len(columns.split("|")):
            continue
        node = nodes[0]
        if (
            node.findtext("YrCd") != "20" + c[-4:-2]
            or node.findtext("MnthCd") != c[-2:]
            or node.findtext("PrdCd") != p
            or node.findtext("ExchCd") != "XZCE"
            or node.findtext("PrdTp") != "期货"
            or node.findtext("MaxOrdSz") != "限价指令1000手|市价指令200手"
            or len(node.findall("TradingLimit")) != 1
            or len(node.find("TradingLimit")) != 0
            or node.findtext("TradingLimit") is None
        ):
            continue
        amount = rows[0][-1].strip()
        reference_amount = node.findtext("TradingLimit")
        if amount != reference_amount or (
            amount and not (include_numeric and re.fullmatch(r"[1-9][0-9]*", amount))
        ):
            info[c] = "LIMIT_CONFLICT_OR_NONEMPTY"
            continue
        proof = dict(
            exchange_contract=key,
            clearing_limit=amount,
            reference_limit=reference_amount,
            clearing_sha256=sha256(clearing).hexdigest(),
            reference_sha256=sha256(reference).hexdigest(),
        )
        if columns.split("|")[1] == "当日结算价":
            proof["settlement"] = rows[0][1].strip().replace(",", "")
        proofs[c] = dict(
            source=CZCE_DATED_DAILY_LIMIT,
            physical_contract=c,
            trading_days={str(day): proof},
            urls=urls,
            capture_at=_clock().isoformat(),
        )
    info["unverified"] = sorted(set(contracts) - proofs.keys())
    return proofs


def _witness(record, contract, day, known):
    require(
        record["source"] == CZCE_DATED_DAILY_LIMIT
        and record["physical_contract"] == contract
        and record["urls"] == _urls(day)
        and datetime.fromisoformat(record["capture_at"]) <= known
        and list(record["trading_days"]) == [str(day)],
        "PAPER_CZCE_IDENTITY",
    )
    row = record["trading_days"][str(day)]
    require(
        row["exchange_contract"] == contract[:-4] + contract[-3:]
        and all(
            re.fullmatch("[0-9a-f]{64}", row[k])
            for k in ("clearing_sha256", "reference_sha256")
        )
        and row["clearing_limit"] == row["reference_limit"],
        "PAPER_CZCE_CONFLICT",
    )
    return row


def _verify_pending(data, minimum):
    # A bounded local simulation, never a dated exchange assertion. One deferred
    # opening plus one entry per bucket, at the account cap in the FOUR profile.
    proof = data["opening_limit_evidence"]
    day = date.fromisoformat(data["day"])
    previous = date.fromisoformat(proof["previous"])
    known = datetime.fromisoformat(data["known"])
    c = data["contract"]
    require(
        c in AS_OF_CONTRACTS
        and previous < day == known.astimezone(CST).date()
        and known.astimezone(CST).hour < 15
        and proof["target"] == str(day)
        and proof["responses"] == ["HTTP_404"] * 2
        and proof["parameter"] == "NaN"
        and minimum == 1
        and data["opening_slots"] <= 6
        and set(proof["controls"]) == set(CONTROLS),
        "PAPER_CZCE_PENDING_UNPROVEN",
    )
    row = _witness(proof["prior"], c, previous, known)
    require(
        row["clearing_limit"] == ""
        and D(row["settlement"]) == D(data["prev_settlement"]) > 0,
        "PAPER_CZCE_PRIOR_CONFLICT",
    )
    for name, control in proof["controls"].items():
        other = _witness(control["prior"], name, previous, known)
        require(
            all(other[k] == row[k] for k in ("clearing_sha256", "reference_sha256"))
            and control["day"] == str(day)
            and re.fullmatch("[1-9][0-9]*", other["clearing_limit"])
            and D(other["clearing_limit"]) == D(control["current"]),
            "PAPER_CZCE_CONTROL_CONFLICT",
        )


def _intraday_limits(settings, day, pending, params, audit):
    missing = [
        r["order_book_id"]
        for r in params
        if r.get("order_book_id") in pending.values()
        and product(r["order_book_id"]) in CZCE_MARKET
        and "max_order_quantity" in r
        and public_value(r["max_order_quantity"]) is None
        and _row_date(r) == day
    ]
    if not missing:
        return {}
    log = audit["czce"] = {}
    proofs = _clear_proofs(day, missing, log)
    eligible = {product(c): c for c in missing if c in AS_OF_CONTRACTS}
    responses = log[str(day)]["responses"]
    if not eligible or responses != ["HTTP_404"] * 2:
        return proofs

    # The prior table remains dated to its own session. A missing field,
    # outage, mixed publication, positive prior limit or changed control
    # must never be interpreted as an unrestricted contract.
    try:
        dates = _metadata(settings, day, eligible, previous=True)
        require(len(set(dates.values())) == 1, "PAPER_CZCE_CALENDAR")
        previous = next(iter(dates.values()))
        prior = _clear_proofs(
            previous, [*eligible.values(), *CONTROLS], log, include_numeric=True
        )
        controls = {}
        for c in CONTROLS:
            rows = [r for r in params if r.get("order_book_id") == c]
            require(
                len(rows) == 1 and _row_date(rows[0]) == day and c in prior,
                "PAPER_CZCE_CONTROL_MISSING",
            )
            controls[c] = dict(
                day=str(day),
                current=public_value(rows[0]["max_order_quantity"]),
                prior=prior[c],
            )
        for c in eligible.values():
            rows = [r for r in params if r.get("order_book_id") == c]
            if len(rows) != 1 or c not in prior:
                continue
            raw = rows[0]["max_order_quantity"]
            if isinstance(raw, float) and math.isnan(raw):
                proofs[c] = dict(
                    source=AS_OF,
                    target=str(day),
                    previous=str(previous),
                    parameter="NaN",
                    responses=responses,
                    controls=controls,
                    prior=prior[c],
                )
    except Exception as exc:
        log["pending_error"] = _code(exc)
    return proofs


def limit_check(root, day, contract, now):
    folder = _folder(root, day)
    product(contract)
    if not (folder / f"{contract}-trading.json").exists():
        return "NO_TRADING_TERMS"
    data = _load(root, day, contract, now, "trading")
    _terms(data)
    if (data.get("opening_limit_evidence") or {}).get("source") not in (AS_OF, FOUR_AS_OF):
        return "LIMIT_DIRECT"
    if not (folder / f"{contract}-dated_limit.json").exists():
        return "LIMIT_PENDING"
    try:
        check = _load(root, day, contract, now, "dated_limit")
    except ValueError as exc:
        if _code(exc) == "PAPER_TERMS_NOT_KNOWN":
            return "LIMIT_PENDING"
        raise
    require(check["original"] == _digest(data), "PAPER_CZCE_IDENTITY")
    row = _witness(
        check["proof"], contract, day, datetime.fromisoformat(check["known"])
    )
    return "LIMIT_MATCH" if row["clearing_limit"] == "" else "LIMIT_DIFFERENCE"


def _limit_compare(root, day, contracts, now, audit):
    pending = [
        c
        for c in contracts
        if c in AS_OF_CONTRACTS and limit_check(root, day, c, now) == "LIMIT_PENDING"
    ]
    if not pending:
        return
    folder = _folder(root, day)
    proofs = _clear_proofs(
        day, pending, audit.setdefault("czce", {}), include_numeric=True
    )
    for c, proof in proofs.items():
        original = _load(root, day, c, now, "trading")
        _publish(
            folder / f"{c}-dated_limit.json",
            dict(
                version=VERSION,
                kind="dated_limit",
                contract=c,
                day=str(day),
                known=_clock().isoformat(),
                original=_digest(original),
                proof=proof,
            ),
        )


def _fee_compare(client, folder, day, contracts):
    rows = _records(
        client.api.futures.get_trading_parameters(
            sorted(contracts), start_date=str(day), end_date=str(day), fields=FIELDS[2:]
        )
    )
    for c in contracts:
        found = [r for r in rows if r.get("order_book_id") == c and _row_date(r) == day]
        if len(found) != 1:
            continue
        fees = {k: public_value(found[0].get(k)) for k in FIELDS[2:]}
        if any(i is None for i in fees.values()) or fees["commission_type"] not in (
            "by_money",
            "by_volume",
        ):
            continue
        if any(D(fees[k]) < 0 for k in FIELDS[3:]):
            continue
        _publish(
            folder / f"{c}-dated_fees.json",
            dict(
                version=VERSION,
                kind="dated_fees",
                contract=c,
                day=str(day),
                known=_clock().isoformat(),
                source="futures.get_trading_parameters",
                fees=fees,
            ),
        )


def fee_check(root, day, contract, now):
    product(contract)
    folder = _folder(root, day)
    if not (folder / f"{contract}-trading.json").exists():
        return "NO_TRADING_TERMS"
    if not (folder / f"{contract}-dated_fees.json").exists():
        return "FEE_PENDING"
    try:
        fees = _load(root, day, contract, now, "dated_fees")["fees"]
        raw = _load(root, day, contract, now, "trading")["observed_fees"]["raw"]
        match = fees["commission_type"] == raw["commission_type"] and all(
            D(fees[k]) == D(raw[b])
            for k, b in zip(FIELDS[3:], FEE_KEYS[1:], strict=True)
        )
        return "FEE_MATCH" if match else "FEE_DIFFERENCE"
    except Exception as exc:
        if _code(exc) == "PAPER_TERMS_NOT_KNOWN":
            return "FEE_PENDING"
        raise ValueError(_code(exc)) from None


def fee_review(root, day, mapping, entries, now):
    """Reprice the exact executed legs with dated rates, never mutate posted cash."""
    from guiyi_quant.htdy_paper.local import _restore

    legs = {c: [] for c in mapping.values()}
    for _, event in entries:
        if event["operation"] != "execute" or not event["effect"]:
            continue
        bar = _restore(event["facts"]["bar"])
        if bar.day == day:
            fill = _restore(event["effect"])
            legs.setdefault(fill["contract"], []).append((fill, bar))
    result = {}
    for c, rows in legs.items():
        folder = root if c in mapping.values() else root / "roll"
        # Dated exchange fees never include the independent simulation slippage charge.
        posted = sum((fill.get("commission", fill["fee"]) for fill, _ in rows), D(0))
        item = result[c] = dict(
            fills=len(rows),
            posted=str(posted),
            dated=None,
            difference=None,
            status="FEE_UNVERIFIED",
        )
        try:
            status = fee_check(folder, day, c, now)
            if status not in ("FEE_MATCH", "FEE_DIFFERENCE"):
                item["status"] = status
                continue
            evidence = _load(folder, day, c, now, "dated_fees")
            require(
                evidence["source"] == "futures.get_trading_parameters",
                "PAPER_FEE_SOURCE_INVALID",
            )
            fees = evidence["fees"]
            amount = D(0)
            with localcontext() as ctx:
                ctx.prec = 38
                for fill, bar in rows:
                    field = {
                        "open": FIELDS[3],
                        "close": FIELDS[4],
                        "close_today": FIELDS[5],
                    }[fill["effect"]]
                    rate = D(fees[field])
                    require(
                        rate.is_finite()
                        and rate >= 0
                        and fees["commission_type"] in ("by_money", "by_volume"),
                        "PAPER_FEE_TYPE_INVALID",
                    )
                    unit = (
                        fill["price"] * bar.multiplier
                        if fees["commission_type"] == "by_money"
                        else D(1)
                    )
                    amount += unit * rate * abs(fill["signed_quantity"])
                item.update(
                    status=status, dated=str(amount), difference=str(amount - posted)
                )
        except (ArithmeticError, KeyError, TypeError, ValueError, OSError):
            # A corrupt or absent comparison is not evidence of a zero fee.
            continue
    return result


def attempts(root, day):
    directory = _folder(root, day, create=True)
    return sum(
        (directory / f"{version}-{tag}.start").exists()
        for version in ("v2", "v3")
        for tag in ("night1", "night2", *DAY_SLOTS, *SETTLE_SLOTS)
    )


def refresh(
    root: Path, day: date, contracts: dict[str, str], now: datetime,
    *, clocks: dict[str, list[datetime]] | None = None,
) -> dict[str, str]:
    """Bounded to a single mapping pass per slot. Never backfill missed trading slots."""
    require(
        contracts and all(product(c) == p for p, c in contracts.items()),
        "PAPER_TERMS_SCOPE",
    )
    kind, tag = _slot(day, now)
    folder = _folder(root, day, create=True)
    if (
        now.astimezone(CST).date() < day
        and 300 <= now.astimezone(CST).hour * 100 < 2100
    ):
        return dict.fromkeys(contracts, "PAPER_WAITING_FIRST_SESSION")
    if kind == "closed":
        return dict.fromkeys(contracts, "PAPER_SETTLEMENT_PENDING")
    if "jm" in contracts or "eb" in contracts:
        # Friday night and Monday daytime can share a trade date. Use the
        # already verified schedule, without extra weekend calls or attempts.
        if now.astimezone(CST).date() > day:
            return dict.fromkeys(contracts, "PAPER_SETTLEMENT_PENDING")
        if kind == "trading":
            require(clocks and clocks.keys() == contracts.keys(), "PAPER_CLOCKS_MISSING")
            endpoint = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
            if not any(endpoint in group for group in clocks.values()):
                return dict.fromkeys(contracts, "PAPER_WAITING_FIRST_SESSION")
    start = folder / f"v3-{tag}.start"
    done = folder / f"v3-{tag}.done"
    if start.exists():
        if not done.exists():
            return dict.fromkeys(contracts, "PAPER_CAPTURE_INCOMPLETE")
        record = _read(done)
        require(record["contracts"] == contracts, "PAPER_MAPPING_CHANGED")
        return record["status"]
    require(abs((_clock() - now).total_seconds()) < 120, "PAPER_CAPTURE_CLOCK")
    _publish(
        start, dict(day=str(day), contracts=contracts, at=now.isoformat(), kind=kind)
    )
    statuses = {}
    audit = {}
    if kind == "settlement":
        try:
            _limit_compare(root, day, contracts.values(), now, audit)
        except Exception as exc:
            audit["limit_error"] = _code(exc)
    try:
        settings, _ = load_private_execution_settings(
            runtime_directory() / "project.env"
        )
        windows = _metadata(settings, day, contracts)
        pending = {}
        margins = {}
        check_margin = kind == "settlement" and int(tag) >= MARGIN_START
        for p, c in contracts.items():
            if check_margin:
                if (folder / f"{c}-margin.json").exists():
                    for sign in (-1, 1):
                        load_settlement_margin(root, day, c, now, sign)
                else:
                    margins[p] = c
            if (folder / f"{c}-{kind}.json").exists():
                loader = load_terms if kind == "trading" else load_settlement
                loader(root, day, c, now)
                statuses[p] = "READY"
            elif kind == "trading" and now < windows[p][0].start:
                statuses[p] = "PAPER_WAITING_FIRST_SESSION"
            else:
                pending[p] = c
        comparisons = [
            c
            for c in contracts.values()
            if kind == "settlement" and fee_check(root, day, c, now) == "FEE_PENDING"
        ]
        if pending or margins or comparisons:
            client = RQDataClient(settings=settings)
            quota = client.api.user.get_quota()
            require(
                quota["bytes_limit"] - quota["bytes_used"] >= 2 * 1024 * 1024,
                "PAPER_QUOTA_INSUFFICIENT",
            )
            if kind == "trading":
                query = list(pending.values())
                if AS_OF_CONTRACTS.intersection(query):
                    query.extend(c for c in CONTROLS if c not in query)
                raw = client.api.futures.get_trading_parameters(query, fields=PARAMS)
                # Do not let DataFrame construction turn absent keys in sparse
                # record lists into an apparently observed numerical NaN.
                params = tuple(raw) if isinstance(raw, (list, tuple)) else _records(raw)
                observed = _observed_fees(client, set(pending.values()))
                proofs = _intraday_limits(settings, day, pending, params, audit)
                if set(contracts) == set(FOUR_CAPS):
                    for c, proof in proofs.items():
                        if proof.get("source") == AS_OF:
                            proofs[c] = dict(proof, source=FOUR_AS_OF)
            results = {}
            for p, c in pending.items():
                audit[p] = {}
                try:
                    if kind == "trading":
                        results[p] = _trading(
                            client,
                            c,
                            day,
                            windows[p],
                            params,
                            audit[p],
                            observed.get(c),
                            proofs.get(c),
                        )
                    else:
                        results[p] = _settlement(client, c, day, windows[p])
                except Exception as exc:
                    statuses[p] = _code(exc)
            require(
                windows == _metadata(settings, day, contracts), "PAPER_MAPPING_CHANGED"
            )
            for p, data in results.items():
                data["known"] = _clock().isoformat()
                try:
                    if kind == "trading":
                        _terms(data)
                    _publish(folder / f"{pending[p]}-{kind}.json", data)
                    statuses[p] = "READY"
                except Exception as exc:
                    statuses[p] = _code(exc)
            if comparisons:
                try:
                    _fee_compare(client, folder, day, comparisons)
                except Exception:
                    audit["fee_check"] = "FEE_PENDING"
            if margins:
                try:
                    next_days = _metadata(settings, day, margins, successors=True)
                    for p, c in margins.items():
                        try:
                            data = _margin(client, c, day, next_days[p])
                            require(
                                _metadata(settings, day, {p: c}, successors=True)[p]
                                == next_days[p],
                                "PAPER_SETTLEMENT_CALENDAR",
                            )
                            data["known"] = _clock().isoformat()
                            _publish(folder / f"{c}-margin.json", data)
                        except Exception as exc:
                            statuses[p] = _code(exc)
                except Exception as exc:
                    for p in margins:
                        statuses[p] = _code(exc)
    except Exception as exc:
        for p in contracts:
            statuses.setdefault(p, _code(exc))
    _publish(
        done,
        dict(
            contracts=contracts, status=statuses, audit=audit, at=_clock().isoformat()
        ),
    )
    return statuses
