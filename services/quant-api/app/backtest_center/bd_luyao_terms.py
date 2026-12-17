"""Reviewed order rules for BD/Luyao. The signed archive supplies dated costs and quantity fields."""
from dataclasses import replace
from datetime import date
from hashlib import sha256
import json
from pathlib import Path
from decimal import Decimal

from .codec import digest
from .errors import BacktestError
from .historical_plus_costs import COMBINED_COST_INDEX_SHA256

RB_LIMIT = "bd_luyao_shfe_rb_opposing_limit_next_open_v1"
UR_MARKET = "bd_luyao_czce_ur_market_next_open_v1"
# SHFE general order rules, daily opening limits and zero-fee order message bands.
RB_SOURCES = (
    "https://www.shfe.com.cn/upload/20230726/1690368994037.pdf#page=22",
    "https://www.shfe.cn/specialtopic/investor/trade/",
    "https://www.qhfco.net/customer-service/trading-guide/trading-notice/b15f0f61-fae7-4efb-b99a-493d16bcd4dc",
    "https://www.htfc.com/main/a/20240531/80164312.shtml",
    "https://webtrade.htfc.com/main/a/20241018/80169450.shtml",
)
# UR product rule art. 7, 2023-12-08 and 2024-04-24 overrides, and the 2024-10-25 fee introduction.
UR_SOURCES = (
    "https://np-newsimg.dfcfw.com/download/A2_cms_f_20231123161535707871?abc4003.pdf%3F=&direct=1#page=1",
    "https://www.czce.com.cn/cn/uploadfile/2024/02/07/20240207112158603.pdf#page=1",
    "https://www.czce.com.cn/cn/rootfiles/2024/01/12/1703387901670861-1703387901697575.pdf#page=45",
    "https://www.czce.com.cn/cn/rootfiles/2024/05/14/1715231508604497-1715231508619387.pdf#page=49",
    "https://www.bocifco.com/newsinfo.aspx?cid=3&id=49175",
    "https://www.qhfco.net/customer-service/trading-guide/trading-notice/b15f0f61-fae7-4efb-b99a-493d16bcd4dc",
)
RB = frozenset("RB2405 RB2410 RB2501 RB2505 RB2510 RB2601 RB2605 RB2610 RB2701".split())
UR = {
    "UR2405": "ae0d7c4d532a97b68d45161e2396c3bc3db8f25e0c43c38ac0c1bd1a9cff6bfb",
    "UR2409": "aa129dac67ff8223f0e54d1871a20d80adb2dc95029a5f45f37844a9d25fda32",
    "UR2501": "b52a5c7a445354dc85ce6c5b71320f79552814a8503a1b2bd875882985feca0b",
    "UR2505": "5d63803a40e2807009c5856b22ec2212a110360a906574a8b56c5bbc96f44427",
    "UR2509": "ce190a376f29ad4f6902922318528052b3eecc131547288f6c8e29072d5acca2",
    "UR2601": "2abee8607b2391165c2af280c316a41f00dd58bcd0a5ea5152fa75ccc9dfa140",
    "UR2605": "f48ff0778cf71bbb5ff0f68488d46a4c78970673279615f92057d8669e18e06b",
    "UR2609": "5cc27d5fa2d7572f96a4868d4afb2fadf5a931b4a81fecc4430582afc78412e7",
    "UR2701": "48b0a5919f3f79a0d65f9fd896c4bd0b60c5c2b28dc23dd161541ae175f343c2"
}


def limit_file(contract):
    return Path(__file__).resolve().parent / "inputs" / f"czce-{contract.lower()}-fusion-limits.json"


def dated_account(config):
    return config.strategy_id == "bd_luyao" and config.product in ("rb", "ur")


def bounds(contract, day, row):
    """Minimum opening, maximum per instruction, separate daily gross open cap (if applicable)."""
    if (contract not in RB and contract not in UR) or not date(2024, 1, 1) <= day <= date(2026, 12, 2):
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
    if contract in RB:
        result = (1, 500, 32000)
    elif contract == "UR2405":
        result = (4, 200, 2000)
    elif contract == "UR2409" and day >= date(2024, 4, 24):
        result = (1, 200, 2000)
    else:
        # Both exchange tables must independently confirm this absence below.
        result = (1, 200, None)
    if (row["contract"] != contract or row["trading_date"] != day.isoformat()
            or Decimal(row["min_order_quantity"]) != result[0]
            or (None if row["max_order_quantity"] is None else Decimal(row["max_order_quantity"])) != result[2]):
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
    return result


def reviewed_terms(profile, frequency):
    archived = profile.historical_costs
    if frequency != "30m" or archived.index_sha256 != COMBINED_COST_INDEX_SHA256:
        raise BacktestError("PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED")
    contract = profile.contract
    limits = {day: bounds(contract, day, row) for day, row in archived.rows.items()}
    policy, sources = (RB_LIMIT, RB_SOURCES) if contract in RB else (UR_MARKET, UR_SOURCES)
    if contract in UR:
        from .plus_costs import _read, _verify_czce_daily_limits

        path = limit_file(contract)
        try:
            raw = _read(path)
        except OSError:
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED") from None
        if sha256(raw).hexdigest() != UR[contract]:
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
        # At most nine 30m buckets in 225 minutes including short session tails.
        # Each actual submission also checks remaining gross lots on that day.
        _verify_czce_daily_limits(contract, archived.rows, json.loads(raw), 9,
                                  {d: (lo, 1, hi) for d, (lo, hi, _) in limits.items()})
        profile = replace(profile, path=path, order_terms_sha256=UR[contract])
    proof = digest([policy, sources, UR.get(contract), [(day.isoformat(), limits[day]) for day in sorted(limits)]])
    return replace(profile, quantity_limits=limits, order_policy=policy, order_policy_evidence_sha256=proof,
                   rows_sha256=digest([profile.rows_sha256, proof]), evidence=profile.evidence + sources)
