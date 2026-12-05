"""Replay Luyao research setups on rank-1 or explicitly requested physical 30m segments from MarketDataService."""

import argparse
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime
from hashlib import sha256
import json
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_data.actual_dominant_research import ActualDominantResearchSegmentLoader
from app.market_data.catalog import MarketCatalog
from app.market_data.domain import BarFrequency, ContractTradingDayQuery, canonical_bar_source_sha256
from app.market_data.market_data_service import MarketDataError, MarketDataService
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import load_private_readonly_settings
from guiyi_quant.compute import BarSeries, CompletedBar, SeriesIdentity
from guiyi_quant.compute.contracts import require_aware
from guiyi_quant.compute.patterns import FORMULA_VERSION as PATTERN_VERSION
from guiyi_quant.luyao_strategy import FORMULA_VERSION, PROFILE_ID, STRATEGY_ID, replay


def segment_report(product, contract, segment_id, rows, since, sessions):
    digest = sha256()
    bars = []
    for row in rows:
        clocks = [w for w in sessions[row.trading_day] if w.start < row.bar_end <= w.end]
        if len(clocks) != 1 or row.is_strict_no_trade or row.low <= 0:
            raise ValueError("LUYAO_SERIES_QUALITY_OR_SESSION_UNVERIFIED")
        digest.update(bytes.fromhex(canonical_bar_source_sha256(row)))
        bars.append(CompletedBar(
            contract, segment_id, row.trading_day, clocks[0].start.isoformat(),
            row.bar_end, row.bar_end, row.bar_end, float(row.open), float(row.high),
            float(row.low), float(row.close), float(row.volume), "VALID",
        ))
    identity = SeriesIdentity(product, contract, segment_id, "30m", digest.hexdigest())
    series = BarSeries(identity, tuple(bars))
    by_clock = {row.bar_end: row for row in rows}
    observed = []
    setups = replay(series, as_of=bars[-1].available_at)
    cutoff = next(row.bar_end for row in rows if row.trading_day >= since)
    if replay(series, as_of=cutoff) != tuple(setup for setup in setups if setup.available_at <= cutoff):
        raise ValueError("LUYAO_REPLAY_PREFIX_MISMATCH")
    for setup in setups:
        row = by_clock[setup.bar_end]
        if row.trading_day >= since:
            observed.append(dict(
                kind=setup.kind, trigger=setup.trigger, side=setup.side, pattern_id=setup.pattern_id,
                bar_end=setup.bar_end.isoformat(), confirmed_at=setup.confirmed_at.isoformat(),
                available_at=setup.available_at.isoformat(), input_prefix_digest=setup.input_prefix_digest,
                pattern_parameters_hash=setup.pattern_parameters_hash,
                reference_price=str(setup.reference_price), boundary_price=str(setup.boundary_price),
                trading_day=row.trading_day.isoformat(),
                open_interest=None if row.open_interest is None else format(row.open_interest, 'f'),
            ))
    sample = tuple(row for row in rows if row.trading_day >= since)
    return dict(
        source=asdict(identity), first_bar_end=bars[0].bar_end.isoformat(),
        last_bar_end=bars[-1].bar_end.isoformat(), bars=len(bars),
        sample_bars=len(sample), sample_low=str(min(row.low for row in sample)),
        sample_high=str(max(row.high for row in sample)), final_close=str(sample[-1].close),
        counts_by_pattern=dict(sorted(Counter(item["kind"] for item in observed).items())),
        counts_by_trigger=dict(sorted(Counter(item["trigger"] for item in observed).items())),
        setups=observed,
    )


def run(market, product, since, through):
    loader = ActualDominantResearchSegmentLoader(market)
    loaded = loader.load(symbol=product, frequencies=(BarFrequency.M30,), since=since, through=through)
    rows = loaded.results[BarFrequency.M30].bars
    days = tuple(dict.fromkeys(row.trading_day for row in rows))
    sessions = loader.sessions(symbol=product, trading_days=days)
    segments = []
    for owner in loaded.authoritative_segments:
        owned = tuple(row for row in rows if owner.start_trading_day <= row.trading_day <= owner.end_trading_day)
        if not owned:
            raise ValueError("LUYAO_OWNER_WITHOUT_INPUT")
        segment_id = f"{owner.contract}:{owner.start_trading_day}"
        segments.append(segment_report(product, owner.contract, segment_id, owned, since, sessions))
    return envelope(since, through, segments, "MainContractMap rank=1")


def physical(market, product, contract, warmup, since, through, cutoff):
    if not warmup <= since <= through:
        raise ValueError("LUYAO_WINDOW_INVALID")
    require_aware(cutoff)
    request = ContractTradingDayQuery(product, contract, BarFrequency.M30, warmup, through)
    result = market.query_contract_trading_days(request)
    if result.requested_trading_day_window != (warmup, through):
        raise ValueError("LUYAO_PHYSICAL_WINDOW_CLIPPED")
    rows = tuple(row for row in result.bars if row.bar_end <= cutoff)
    if not rows or rows[-1].trading_day != through or rows[-1].bar_end != cutoff:
        raise ValueError("LUYAO_PHYSICAL_CUTOFF_NOT_FOUND")
    days = tuple(dict.fromkeys(row.trading_day for row in rows))
    sessions = ActualDominantResearchSegmentLoader(market).sessions(symbol=product, trading_days=days)
    segment_id = f"physical:{request.contract}:{warmup}"
    segment = segment_report(product, request.contract, segment_id, rows, since, sessions)
    return envelope(since, through, [segment], "explicit physical contract, rank not required")


def envelope(since, through, segments, scope):
    return dict(strategy=STRATEGY_ID, formula_version=FORMULA_VERSION, profile_id=PROFILE_ID, pattern_version=PATTERN_VERSION,
                source=f"MarketDataService, RQData historical Canonical, {scope}",
                clock_policy="historical bar_end models availability, not feed arrival; decision strictly after available_at",
                since=since.isoformat(), through=through.isoformat(), segments=segments)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--window", nargs=3, action="append",
                        metavar=("PRODUCT", "SINCE", "THROUGH"), help="Trading dates, inclusive; repeat for more samples.")
    mode.add_argument("--physical", nargs=6, action="append",
                      metavar=("PRODUCT", "CONTRACT", "WARMUP", "SINCE", "THROUGH", "CUTOFF"),
                      help="Exact physical contract, trading dates and last inclusive bar_end with offset.")
    mode.add_argument("--flow", nargs=4, metavar=("PRODUCT", "CONTRACT", "SINCE", "THROUGH"),
                      help="Read physical intraday flow facts for the lecture comparison.")
    args = parser.parse_args()
    engine = None
    try:
        settings, _ = load_private_readonly_settings(Path.home() / "Library/Application Support/GuiyiQuant/project.env")
        root = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
        engine = create_engine(normalize_database_url(settings["DATABASE_URL"]), hide_parameters=True,
                               connect_args={"connect_timeout": 5})
        with Session(engine, autoflush=False) as session, readonly_transaction(session):
            market = MarketDataService(MarketCatalog(session, root), CanonicalMonthlyStore(root))
            if args.flow:
                from luyao_intraday_sample import flow_report

                product, contract, first, last = args.flow
                report = flow_report(market, product, contract, date.fromisoformat(first), date.fromisoformat(last))
            elif args.physical:
                report = [physical(market, product, contract, date.fromisoformat(warmup),
                                   date.fromisoformat(first), date.fromisoformat(last), datetime.fromisoformat(cutoff))
                          for product, contract, warmup, first, last, cutoff in args.physical]
            else:
                report = [run(market, product, date.fromisoformat(first), date.fromisoformat(last))
                          for product, first, last in args.window]
        print(json.dumps(report, ensure_ascii=False, indent=2))
    except MarketDataError as exc:
        parser.exit(1, f"{exc.code}\n")
    except Exception as exc:
        parser.exit(1, f"{type(exc).__name__}\n")
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    main()
