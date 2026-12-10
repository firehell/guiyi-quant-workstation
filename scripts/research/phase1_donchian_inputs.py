"""Prepare read-only market evidence for the isolated P1-10 native runner."""
import argparse
import json
import os
from datetime import date, datetime
from pathlib import Path

from app.api.workstation_settings import PROFILE, RANK1_REPLAY, profile
from app.backtest_center.codec import digest
from app.backtest_center.contracts import BacktestSelection
from app.backtest_center.native_published_signals import read_signal_publications
from app.backtest_center.selection import _dated_sessions, load_selection_plan
from app.db.readonly import readonly_transaction
from app.db.session import SessionLocal
from app.market_data.composition import build_market_data_service
from app.market_data.domain import BarFrequency, ContractTradingDayQuery
from app.runtime_handover import runtime_directory

CUTOFF = datetime.fromisoformat("2026-12-10T21:34:03+08:00")


def prepare(product, frequency, start, end, required_prior_bars=23):
    values, _ = profile(runtime_directory() / PROFILE)
    os.environ.update({name: values[name] for name in RANK1_REPLAY if name in values})
    # Selection supplies only its verified mapping and session calendar.
    selection = BacktestSelection(product=product, signal_frequency="60m", strategy_id="newow_trend",
                                  start=start, end=end)
    plan = load_selection_plan(selection, checkpointed=True)
    segments = []
    sessions = {}
    with SessionLocal() as session, readonly_transaction(session, timeout_seconds=90):
        market = build_market_data_service(session)
        for i, part in enumerate(plan.segments):
            first, last = (date.fromisoformat(part[key]) for key in ("start", "end"))
            through = date.fromisoformat(plan.segments[i + 1]["start"]) if i+1 < len(plan.segments) else last
            warmup = first
            # A shared parameter study may register a longer prefix than a single baseline.
            bars = 0
            while bars < required_prior_bars:
                warmup = market.previous_trading_day(product, warmup)
                if frequency == "60m":
                    from app.market_data.aggregation import expected_intraday_ends
                    bars += len(expected_intraday_ends(market.session_windows(symbol=product, trading_day=warmup), frequency))
                else:
                    bars += 1
            for day, trading in market.calendar_day_facts(symbol=product, since=warmup, through=through):
                if trading:
                    sessions[day.isoformat()] = _dated_sessions(market, product, day)
            evidence = dict(part, warmup=warmup.isoformat(), through=through.isoformat())
            if frequency == "1d":
                evidence["publications"] = read_signal_publications(
                    market, product=product, contract=part["contract"], frequency=frequency, since=warmup,
                    through=last, activation_start=first, now=CUTOFF,
                )
            else:
                result = market.query_contract_trading_days(ContractTradingDayQuery(
                    product, part["contract"], BarFrequency(frequency), warmup, last))
                evidence["signal_bars"] = [[bar.bar_end.isoformat(),
                                            *[str(getattr(bar, key)) for key in ("open", "high", "low", "close")]]
                                           for bar in result.bars]
            segments.append(evidence)
    return dict(product=product, frequency=frequency, since=start.isoformat(), through=end.isoformat(),
                segments=segments, sessions=sessions, rank1=list(plan.rank1_proof), mapping_sha256=plan.mapping_sha256)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("product")
    parser.add_argument("frequency", choices=("60m", "1d"))
    parser.add_argument("start", type=date.fromisoformat)
    parser.add_argument("end", type=date.fromisoformat)
    parser.add_argument("output", type=Path)
    parser.add_argument("--prior-bars", type=int, choices=(20, 22, 23), default=23)
    args = parser.parse_args()
    try:
        payload = prepare(args.product, args.frequency, args.start, args.end, args.prior_bars)
    except Exception as exc:
        if not getattr(exc, "code", None):
            raise
        print(json.dumps({"status": "excluded", "code": exc.code, "day": str(getattr(exc, "trading_day", None)),
                          "contract": getattr(exc, "contract", None)}))
        raise SystemExit(2)
    with args.output.open("x") as stream:
        json.dump({"sha256": digest(payload), "payload": payload}, stream, separators=(",", ":"))
    print(json.dumps({"status": "verified", "mapping_days": len(payload["rank1"]), "sha256": digest(payload)}))
