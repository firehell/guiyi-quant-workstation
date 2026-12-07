"""Pinned exchange order terms and cost supplements for historical INE EC research."""

from collections import defaultdict
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

from .errors import BacktestError

POLICY = "ine_ec_reviewed_dated_limit_order_research_v1"
LIMIT_ORDER_CONFIRMATION = "https://www.shfe.com.cn/publicnotice/notice/202606/t20260618_832173.html"
ORDER_ERROR = "PLUS_HISTORICAL_ORDER_RULES_UNVERIFIED"
FILES = {
    "EC2404": "7a710a66ff14df569d4ecd057b32e96382de9640f76cffac24c2c04d96690abf",
    "EC2406": "205ceca8b7f1e25f49092f29cb85fdd7de027333dd9a1d222ebd2ba6480debab",
    "EC2408": "2caaceade5903dc8e4fda0175ec77fbbeb3e409b4dbd79b5a8a04f6471e8dd4e",
    "EC2410": "f48c0b76ccf45f2a41517da615f3179cbda2aaf3aa26e29e76d10dfe05a043ad",
    "EC2412": "080d67dd629834b32ccd276604d663a4a99f1f7c5d352afe11b28c4577f5ebb3",
    "EC2502": "fb5adeeb36920eb11193c91ee3ecfdda5e53922f615d8acc1d3c7dde5970d4b4",
    "EC2504": "650e75df2076189ec61de17c990ee199acf6236d88defe9f7aba93777ff4e83b",
    "EC2506": "2d94beac56dee9559f0847f47db8ed6151d1866e8608c2dfa4890321be9d657e",
    "EC2508": "cfeb7564a2096d41fbe90c6233cb723b68338afe310e49b33fda1c4f7ad16af3",
    "EC2510": "81c13c958eb4251b90044bbdd35225fe2827b68c8e2e15f67aa502001a9949e2",
    "EC2512": "ea4be5f4a2e12245f9c7c8869fd78f6ecd74a1bed83cafcfae1b8a39a311287a",
    "EC2602": "861ee29463d67badd457dd64173041ff0fda08863accf591cc362de8e81fa4e7",
    "EC2604": "c254939327e345ca3a73f605839f7c9029f14bd2bf49ff184a3eef9acc5261af",
    "EC2606": "76b67828e7cf571b3d6553a6ef8d8abf503b5630aebb74cdca723696e98d4ccd",
    "EC2607": "eb1d48d5ef1efe3d0b20d32bb025e0fa13f22c02fc05f275a26701928e77e91a",
    "EC2608": "37278a5c654d2bff2621ab46b458df1edd715027fab488a0d6e39fd4dcc307c6",
    "EC2610": "026e02a8f58d0118d06a6f79a6ef1ef0051995f92aaa75be16f821ba73b5f04b",
    "EC2611": "0bcc305da008ff62667cd127134037b46e278eaa96076440646aa4d83f44a274",
    "EC2612": "15aaf287f9367123802c03e24a5a868313e09aa759f832902303b659f1dbc5f2",
    "EC2701": "d6a1cbf96d697fe951b0d3ee1e85e089c29a0d6f8890395daa87c9b595e4b629",
}
_PERIODS = frozenset(("15m", "30m", "60m"))
_MAX_FILE_BYTES = 128 * 1024
_HEX = re.compile(r"[0-9a-f]{64}")
_MARGIN_FIELDS = ("long_margin_ratio", "short_margin_ratio")


def read(contract, days):
    expected = FILES[contract]
    path = Path(__file__).with_name("inputs") / f"ine-{contract.lower()}-official-order-terms.json"
    try:
        with path.open("rb") as stream:
            encoded = stream.read(_MAX_FILE_BYTES + 1)
        if len(encoded) > _MAX_FILE_BYTES or sha256(encoded).hexdigest() != expected:
            raise ValueError()
        proof = json.loads(encoded)
        if (proof["contract"] != contract or proof["policy"] != POLICY
                or not _HEX.fullmatch(proof["historical_cost_member_sha256"])):
            raise ValueError()
        rows = {day: proof["days"][day.isoformat()] for day in days}
    except (OSError, ValueError, TypeError, KeyError):
        raise BacktestError(ORDER_ERROR) from None
    return path, expected, proof["historical_cost_member_sha256"], proof["sources"], rows


def opening_budget(rows, sources, signal_frequency, verified_sessions):
    from .native_signal_bars import intraday_opening_slots
    from .plus_inputs import MINUTE

    if not rows or signal_frequency not in _PERIODS or verified_sessions is None:
        raise BacktestError(ORDER_ERROR)
    sessions_by_day = defaultdict(list)
    for session in verified_sessions:
        sessions_by_day[session.day].append(session)
    opening = {}
    for day, row in rows.items():
        windows = tuple(sessions_by_day[day])
        report_minutes = sum((session.end - session.start) // MINUTE for session in windows)
        if not 0 < report_minutes <= 225 or 4 * report_minutes > row["free_order_messages"]:
            raise BacktestError("PLUS_ORDER_REPORT_FEE_UNVERIFIED")
        if not sources.get(row["report_notice"]):
            raise BacktestError("PLUS_ORDER_REPORT_FEE_UNVERIFIED")
        cap = row["opening_cap"]
        slots = intraday_opening_slots(windows, signal_frequency)
        if type(cap) is not int or cap < max(1, slots) or not sources.get(row["cap_notice"]):
            raise BacktestError("PLUS_DAILY_OPENING_LIMIT_UNVERIFIED")
        opening[day] = (slots, cap)
    return opening


def supplemental_rows(contract, rows):
    for day, row in rows.items():
        if (witness := row.get("supplement")) is None:
            continue
        if not all(_HEX.fullmatch(witness.get(key, "")) for key in ("trade_parameters_sha256", "settlement_sha256")):
            raise BacktestError("PLUS_COST_PROFILE_NOT_VERIFIED")
        successor = witness.get("successor")
        changes = dict.fromkeys(_MARGIN_FIELDS, {"phase": "preceding_close_settlement", "successor": successor})
        yield day, {
            "contract": contract, "trading_date": day.isoformat(), "commission_type": "by_money",
            "open_commission": witness["open_fee"], "close_commission": witness["close_fee"],
            "close_commission_today": witness["close_today_fee"],
            **dict(zip(_MARGIN_FIELDS, witness["intraday_margin"], strict=True)),
            "settlement_margin": dict(zip(_MARGIN_FIELDS, witness["settlement_margin"], strict=True)),
            "settlement_changes": changes if successor else {},
        }


def verify_costs(historical, member_sha, days, supplement) -> None:
    original = historical.historical_costs
    if original.member_sha256 != member_sha:
        raise BacktestError("PLUS_HISTORICAL_COST_CONFLICT")
    for day in days:
        official = supplement.get(day)
        if day in original.rows and Decimal(original.rows[day]["min_order_quantity"]) != 1:
            raise BacktestError(ORDER_ERROR)
        if official is None:
            continue
        if (historical.rows[day]["commission_type"] != official["commission_type"]
                or any(Decimal(got) != Decimal(official[key])
                       for key, got in historical.rows[day].items() if key != "commission_type")
                or any(Decimal(got) != Decimal(official["settlement_margin"][key])
                       for key, got in historical.margin_at_settlement[day].items())
                or historical.effective_at_settlement.get(day) != (
                    date.fromisoformat(changes["successor"])
                    if (changes := official["settlement_changes"].get("long_margin_ratio")) is not None else None
                )):
            raise BacktestError("PLUS_HISTORICAL_COST_CONFLICT")
