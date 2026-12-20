"""Recompute the identified course cursors from the local read-only MarketDataService."""

from dataclasses import asdict
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

from sqlalchemy import create_engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_data.catalog import MarketCatalog
from app.market_data.domain import BarFrequency
from app.market_data.market_data_service import MarketDataError, MarketDataService
from app.market_data.research_inputs import _wire, payload_hash
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import load_private_readonly_settings
from guiyi_quant import subing_original_short_course as course


TZ = ZoneInfo('Asia/Shanghai')


def _time(text):
    return datetime.fromisoformat(text).replace(tzinfo=TZ)


def _prefix(market, product, contract, frequency, cutoff, trading_day):
    mode = BarFrequency(frequency)
    chunks = tuple(market.iter_contract_replay_chunks(symbol=product, contract=contract, frequency=mode,
                                                     through=trading_day, cutoff=cutoff))
    if any(chunk.source_quality for chunk in chunks):
        raise ValueError(f'SHORT_COURSE_SOURCE_QUALITY {product} {frequency} {trading_day}')
    rows = tuple(row for chunk in chunks for row in chunk.bars)
    expected = market.expected_contract_replay_endpoints(symbol=product, contract=contract, frequency=mode,
                                                        trading_day=trading_day, cutoff=cutoff)
    if not expected or expected[-1] != (cutoff, trading_day):
        raise ValueError(f'SHORT_COURSE_CUTOFF_NOT_COMPLETED {product} {frequency} {trading_day}')
    proof = market.contract_source_evidence(symbol=product, contract=contract, frequency=mode,
                                            before=cutoff + timedelta(microseconds=1))
    bars = tuple(course.CompletedBar(row.bar_end, row.bar_end, row.trading_day, row.close, row.volume) for row in rows)
    digest = payload_hash([asdict(row) for row in rows])
    facts = course.market_facts(product=product, contract=contract, frequency=frequency,
                                source_identity=digest, bars=bars, expected=expected, as_of=cutoff)
    witness = {'market_prefix_sha256': digest, 'catalog_partition_proof_sha256': payload_hash(proof),
               'bars': len(bars), 'since': rows[0].bar_end, 'through': rows[-1].bar_end,
               'last_ohlcv': asdict(rows[-1]), 'facts': asdict(facts), 'volume_ratio': facts.volume_ratio}
    return facts, witness


def replay(market):
    """Fixed course witnesses, without reading any model history or answer artifact."""
    matrix = (
        ('c05_earlier_cursor', 'jm', 'JM2405', '5m', '2024-01-02 10:05', '2024-01-02', '15m', '2024-01-02 10:00', None),
        ('c05_shown_entry_cursor', 'jm', 'JM2405', '5m', '2024-01-04 09:35', '2024-01-04',
         '15m', '2024-01-04 09:30', course.CoursePremise(True, True, True)),
        ('c05_previous_completed_bar', 'jm', 'JM2405', '5m', '2024-01-04 09:30', '2024-01-04',
         '15m', '2024-01-04 09:15', None),
        ('c06_early_comparison', 'sa', 'SA2405', '5m', '2024-01-04 09:15', '2024-01-04',
         '15m', '2024-01-03 23:00', None),
        ('c06_shown_5m_cursor', 'sa', 'SA2405', '5m', '2024-01-04 09:25', '2024-01-04',
         '15m', '2024-01-04 09:15', None),
        ('c09_afternoon_cursor', 'jm', 'JM2405', '15m', '2023-12-01 14:00', '2023-12-01',
         '1d', '2023-11-30 15:00', None),
        ('c09_earlier_night_death', 'jm', 'JM2405', '15m', '2023-12-01 21:30', '2023-12-04',
         '1d', '2023-12-01 15:00', None),
        ('c09_6_8_cursor', 'jm', 'JM2405', '15m', '2023-12-01 22:00', '2023-12-04',
         '1d', '2023-12-01 15:00', None),
    )
    cases = {}
    for label, product, contract, frequency, end, day, upper_frequency, upper_end, premise in matrix:
        at, higher_at, trading_day = _time(end), _time(upper_end), date.fromisoformat(day)
        higher_day = market.previous_trading_day(product, trading_day) if upper_frequency == '1d' else trading_day
        if upper_frequency == '1d' and higher_day != higher_at.date():
            raise ValueError(f'SHORT_COURSE_PRIOR_TRADING_DAY {label}')
        facts, current = _prefix(market, product, contract, frequency, at, trading_day)
        higher, upper = _prefix(market, product, contract, upper_frequency, higher_at, higher_day)
        expected_higher = market.expected_contract_replay_endpoints(
            symbol=product, contract=contract, frequency=upper_frequency, trading_day=trading_day,
            cutoff=at - timedelta(microseconds=1), since=higher_day if upper_frequency == '1d' else trading_day,
        )
        if not expected_higher or expected_higher[-1] != (higher_at, higher_day):
            raise ValueError(f'SHORT_COURSE_LATEST_BACKGROUND_NOT_PROVEN {label}')
        row = {'current': current, 'strict_before_higher': upper,
               'market_only': asdict(course.evaluate_course_short(facts, higher, as_of=at,
                                                                  expected_higher_end=higher_at))}
        if premise:
            row['given_course_premises'] = asdict(premise)
            row['conditional'] = asdict(course.evaluate_course_short(facts, higher, as_of=at,
                                                                      expected_higher_end=higher_at, premise=premise))
        cases[label] = row
    _, later_chart = _prefix(market, 'sa', 'SA2405', '15m', _time('2024-01-04 09:45'), date(2024, 1, 4))
    cases['c06_15m_video_cursor'] = {'scope': 'VISUAL_REFERENCE_ONLY', 'current': later_chart}
    return _wire(cases)


def main():
    settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=90):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            report = replay(market)
    finally:
        engine.dispose()
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except SQLAlchemyError:
        sys.exit('SHORT_COURSE_CATALOG_READ_FAILED')
    except MarketDataError as exc:
        sys.exit(f'SHORT_COURSE_MDS_READ_FAILED {exc.code}')
