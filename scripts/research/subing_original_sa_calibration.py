"""Read-only SA2405 course comparison at four completed-prefix timestamps."""
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import argparse
import json
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_data.catalog import MarketCatalog
from app.market_data.coverage_source import DatabaseCoverageSource
from app.market_data.domain import BarFrequency, ContractTradingDayQuery
from app.market_data.market_data_service import MarketDataService
from app.market_data.research_inputs import _wire, payload_hash, validate_series
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import load_private_readonly_settings

ROOT = Path(__file__).resolve().parents[2]
FRAMES = Path("/Volumes/扩展盘/subing-knowledge-foundation-data/third-camp-v2/refined/closure/frames")
FIRST, LAST = date(2023, 10, 16), date(2024, 1, 4)
CHECKPOINTS = tuple(datetime.fromisoformat(s) for s in (
    "2024-01-03T22:00:00+08:00", "2024-01-04T09:15:00+08:00",
    "2024-01-04T09:30:00+08:00", "2024-01-04T10:00:00+08:00",
))
SYMBOL, CONTRACT = "sa", "SA2405"


def compare(market):
    cutoff = max(window.end for window in market.session_windows(symbol=SYMBOL, trading_day=LAST))
    evidence = {}
    snapshots = {at: {} for at in CHECKPOINTS}
    for frequency in map(BarFrequency, ("15m", "30m", "60m", "1d")):
        proof = market.contract_source_evidence(symbol=SYMBOL, contract=CONTRACT, frequency=frequency, before=cutoff)
        expected = market.expected_contract_replay_endpoints(symbol=SYMBOL, contract=CONTRACT, frequency=frequency,
                                                             trading_day=LAST, cutoff=cutoff, since=FIRST)
        if frequency is BarFrequency.D1:
            bars, breaks = market.query_contract_replay_quality_union(
                symbol=SYMBOL, contract=CONTRACT, through=LAST, cutoff=cutoff, since=FIRST,
            )
            if breaks or tuple((b.bar_end, b.trading_day) for b in bars) != expected:
                raise ValueError("SA2405_CALIBRATION_D1_QUALITY")
        else:
            found = market.query_contract_trading_days(ContractTradingDayQuery(SYMBOL, CONTRACT, frequency, FIRST, LAST))
            validate_series(found, product=SYMBOL, contract=CONTRACT, frequency=frequency, expected=expected)
            bars = found.bars
        if not bars or any(bar.close <= 0 for bar in bars):
            raise ValueError("SA2405_CALIBRATION_POSITIVE_PRICE_REQUIRED")
        evidence[frequency.value] = dict(
            partition_sha256=payload_hash(proof), bar_sha256=payload_hash([b.as_record() for b in bars]),
            expected=len(expected), count=len(bars), first=bars[0].bar_end, last=bars[-1].bar_end,
        )
        ema = bars[0].close
        index = 0
        study = None
        for at in CHECKPOINTS:
            while index < len(bars) and bars[index].bar_end <= at:
                bar = bars[index]
                ema += (bar.close - ema) / Decimal(11)
                study = dict(bar_end=bar.bar_end, close=bar.close, ema21=ema, volume=bar.volume)
                index += 1
            if study is None:
                raise ValueError("SA2405_CALIBRATION_PREFIX_MISSING")
            snapshots[at][frequency.value] = study
    return dict(contract=CONTRACT, trading_days=(FIRST, LAST), evidence=evidence,
                checkpoints=[dict(at=at, by_frequency=snapshots[at]) for at in CHECKPOINTS],
                study_clock="RETROSPECTIVE_COMPLETED_ENDPOINT", use="TEACHING_CONTEXT_NO_ACCOUNT_HANDOVER",
                frame_sha256={path.name: sha256(path.read_bytes()).hexdigest()
                              for second in (3975, 3985, 4005) if (path := FRAMES / f"c005_{second}s.jpg")})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    settings, _ = load_private_readonly_settings(Path.home() / "Library/Application Support/GuiyiQuant/project.env")
    root = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
    engine = create_engine(normalize_database_url(settings["DATABASE_URL"]), connect_args={"connect_timeout": 5})
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=110):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            market.replay_coverage = DatabaseCoverageSource(
                db, ROOT / "data/universe/product_window_starts.csv", reuse_session_windows=True,
            )
            result = compare(market)
    except OperationalError:
        raise SystemExit("SA2405_CALIBRATION_CATALOG_UNREACHABLE") from None
    finally:
        engine.dispose()
    with args.output.open("x") as handle:
        json.dump(_wire(result), handle, ensure_ascii=False, indent=2)
    print(args.output, {frequency: row["count"] for frequency, row in result["evidence"].items()})


if __name__ == "__main__":
    main()
