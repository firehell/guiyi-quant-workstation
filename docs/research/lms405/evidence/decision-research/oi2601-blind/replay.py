"""Replay the preregistered OI2601 night using frozen, side-symmetric LMS primitives."""

import argparse
import json
from collections import Counter
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from guiyi_quant.lms405 import Bar
from guiyi_quant.lms405.portfolio_tasks import REQUIRED, Intent
from guiyi_quant.lms405.public_conditions import Condition
from lms405_plan_driven_replay import (
    MARKET_FACT_PREFIX,
    Evaluation,
    evaluate,
    input_book,
    input_revision,
    local_market_case,
    recovery_price_candidate,
    revision_digest,
)
from lms405_replay import check_session_coverage, ohlc, read_local
from lms405_right_side_study import LOCAL, ONE, US
from lms405_sh_lock_lifecycle import completed, signals
from lms_near405_replay import encoded, sha

OPERATION = "RECOVER_ORIGINAL"
EXPECTED_REGISTRATION = "11761fe023747dd40044664c51ad64e83919bf6e8592cb311a86759d019368b1"


def scoped_market(session, market, contract, window):
    from app.market_data.domain import canonical_bar_source_sha256
    from app.market_data.session_clock import resolved_session_windows_for_trading_day

    day = date.fromisoformat(window["trading_day"])
    previous_day = date.fromisoformat(window["day_close_reference_trading_day"])
    start = datetime.fromisoformat(window["start"])
    cutoff = datetime.fromisoformat(window["cutoff_exclusive"])
    symbol = contract[:-4].lower()
    exchange = market.catalog.exchange_for_symbol(symbol)
    sessions = {
        d: resolved_session_windows_for_trading_day(session, exchange=exchange, symbol=symbol, trading_day=d)
        for d in (previous_day, day)
    }
    night, = [
        item for item in sessions[day]
        if item.is_night and item.window.start == start and item.window.end + 2 * US == cutoff
    ]
    previous_end = max(item.window.end for item in sessions[previous_day] if not item.is_night)
    prior = read_local(market, symbol, contract, "1m", previous_day, previous_day)
    check_session_coverage(prior.bars, {previous_day: sessions[previous_day]}, ONE)
    prior_close, = [bar for bar in prior.bars if bar.bar_end == previous_end]
    result = {
        "contract": contract,
        "trading_day": day,
        "source": "RQData Canonical via read-only MarketDataService.query_contract_trading_days",
        "session_start": night.window.start.astimezone(LOCAL),
        "session_end": night.window.end.astimezone(LOCAL),
        "previous_day_close": {
            "trading_day": previous_day,
            "end": prior_close.bar_end.astimezone(LOCAL),
            "close": str(prior_close.close),
            "source_sha256": canonical_bar_source_sha256(prior_close),
        },
        "completed": {},
    }
    for period in (1, 5):
        step = period * ONE
        source = read_local(market, symbol, contract, f"{period}m", day, day)
        check_session_coverage(source.bars, {day: sessions[day]}, step)
        observed = [bar for bar in source.bars if start + step <= bar.bar_end and bar.bar_end + US < cutoff]
        result["completed"][str(period)] = [
            {
                "end": bar.bar_end.astimezone(LOCAL),
                "ohlc": [str(value) for value in ohlc(bar)],
                "volume": str(bar.volume),
                "source_sha256": canonical_bar_source_sha256(bar),
            }
            for bar in observed
        ]
    return result


def verified_bars(source, contract, window):
    start = datetime.fromisoformat(window["start"])
    cutoff = datetime.fromisoformat(window["cutoff_exclusive"])
    end = cutoff - 2 * US
    if (source["contract"], source["trading_day"], datetime.fromisoformat(source["session_start"]),
            datetime.fromisoformat(source["session_end"])) != (contract, window["trading_day"], start, end):
        raise ValueError("OI2601_MARKET_SCOPE_MISMATCH")
    series = {}
    for period in (1, 5):
        step = period * ONE
        rows = source["completed"][str(period)]
        endpoints = [datetime.fromisoformat(row["end"]) for row in rows]
        if endpoints != [start + step * n for n in range(1, round((end - start) / step) + 1)]:
            raise ValueError("OI2601_MARKET_ENDPOINTS_MISMATCH")
        series[period] = [
            Bar(contract, at, *map(Decimal, row["ohlc"]), start=at - step)
            for at, row in zip(endpoints, rows, strict=True)
        ]
    minutes = series[1]
    minute_volume = [Decimal(row["volume"]) for row in source["completed"]["1"]]
    for offset, (bar, raw) in enumerate(zip(series[5], source["completed"]["5"], strict=True)):
        parts = minutes[5 * offset:5 * (offset + 1)]
        if (parts[0].open, max(m.high for m in parts), min(m.low for m in parts), parts[-1].close) != ohlc(bar):
            raise ValueError("OI2601_FIVE_MINUTE_OHLC_MISMATCH")
        if sum(minute_volume[5 * offset:5 * (offset + 1)]) != Decimal(raw["volume"]):
            raise ValueError("OI2601_FIVE_MINUTE_VOLUME_MISMATCH")
    return series


def replay(registration, market):
    window, rule = registration["window"], registration["replay"]
    start = datetime.fromisoformat(window["start"])
    cutoff = datetime.fromisoformat(window["cutoff_exclusive"])
    split = datetime.fromisoformat(window["split_exclusive"])
    book, plan = input_book(rule["book"]), input_revision(rule["revision"])
    if not max(book.known_at, plan.known_at) < start < split < cutoff:
        raise ValueError("OI2601_REPLAY_TIME_SCOPE_MISMATCH")
    series = verified_bars(market, book.contract, window)
    reference = Decimal(market["previous_day_close"]["close"])
    edge = Decimal(rule["near_edge"])
    rows = []
    for bar in series[1]:
        as_of = bar.end + 2 * US
        result = dict(as_of=as_of, bar_end=bar.end, close=bar.close, model_book="CONTINUE_LOCK", profiles={})
        prefix = {period: completed(bars, start, as_of) for period, bars in series.items()}
        for name, (shape, confirmation) in rule["profiles"].items():
            current = [
                event for event in signals(prefix, shape, confirmation, side=book.direction, start=start, cut=as_of)
                if event["confirmed_at"] == bar.end
            ]
            candidate = recovery_price_candidate(prefix[1], current, edge, book.direction, "FRESH_IN_SEGMENT")
            if candidate is None:
                result["profiles"][name] = {"decision": "WAIT", "geometry": current}
                continue
            deadline = min(plan.expires_at, cutoff - 2 * US, candidate["available_at"] + ONE)
            if as_of >= deadline:
                result["profiles"][name] = {"decision": "WAIT_SESSION_EXPIRY", "geometry": current}
                continue
            request = Intent(book, OPERATION, Decimal(rule["quantity"]), plan.id, deadline)
            fingerprint = sha(encoded([request.scope, name, candidate]).encode())
            source = f"{MARKET_FACT_PREFIX}{revision_digest(plan)}:{fingerprint}"
            facts = tuple(
                Condition(key, request.scope, book.contract, True, candidate["shape_end"] - timedelta(minutes=shape),
                          candidate["available_at"], source, "EVENT_TIME") for key in REQUIRED[OPERATION]
            )
            after, gate = evaluate(book, Evaluation(as_of, request, facts), (plan,), False)
            if after != book or gate["status"] != "INDETERMINATE" or gate["unknown"] != ["SCOPED_APPROVAL"]:
                raise ValueError("OI2601_UNSIGNED_POSITION_CHANGED_OR_GATE_MISMATCH")
            result["profiles"][name] = {
                "decision": "RECOVERY_CANDIDATE", "candidate": candidate, "expires_at": deadline,
                "scope": request.scope, "gate_status": gate["status"], "permission_missing": gate["unknown"],
            }
        rows.append(result)
    summaries = {
        label: {
            name: dict(Counter(row["profiles"][name]["decision"] for row in rows if belongs(row["as_of"])))
            for name in rule["profiles"]
        }
        for label, belongs in (("hour_1", lambda clock: clock <= split), ("hour_2", lambda clock: clock > split))
    }
    opened = series[1][0].open
    return {
        "registration_sha256": EXPECTED_REGISTRATION,
        "market_sha256": sha(encoded(market).encode()),
        "first_minute_open": opened,
        "previous_day_close": reference,
        "open_minus_previous_close": opened - reference,
        "gap_diagnostic": "LOWER_OPEN" if opened < reference else "NOT_LOWER_OPEN",
        "summaries": summaries,
        "timeline": rows,
        "author_action": None,
        "author_wait": None,
        "executable": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--registration", required=True, type=Path)
    parser.add_argument("--market", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--env-file", type=Path, help="Export immutable input from the local read-only MDS.")
    args = parser.parse_args()
    raw = args.registration.read_bytes()
    if sha(raw) != EXPECTED_REGISTRATION:
        parser.error("OI2601_PREREGISTRATION_SHA_MISMATCH")
    registration = json.loads(raw)
    if args.env_file is not None:
        source = local_market_case(
            args.env_file, case=lambda *, market_input: scoped_market(
                *market_input, registration["selection"]["contract"], registration["window"],
            ),
        )
        with args.market.open("x", encoding="utf-8") as stream:
            stream.write(encoded(source))
    source = json.loads(args.market.read_bytes())
    with args.output.open("x", encoding="utf-8") as stream:
        stream.write(encoded(replay(registration, source)))


if __name__ == "__main__":
    main()
