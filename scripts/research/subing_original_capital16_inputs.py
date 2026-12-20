"""Seal read-only physical market evidence for the opened capital-management lesson cursors."""
from dataclasses import asdict
from datetime import date, datetime, timedelta
import gzip
from hashlib import sha256
import json
from pathlib import Path
from zoneinfo import ZoneInfo

from app.market_data.domain import BarFrequency
from app.market_data.research_inputs import _wire, payload_hash, safe_diagnostic
from scripts.research.subing_original_account_witness import archive_days
from scripts.research.subing_original_batch6 import publish
from scripts.research.subing_original_roll_check import ARCHIVE
from scripts.research.subing_phase2_coverage import DATA_ERRORS, ROOT


OUTPUT = ROOT / 'output/subing-original-evidence-16/capital'
INPUT = OUTPUT / 'market.json.gz'
SCOPE = 'FIRST_CAMP_CAPITAL16_PHYSICAL_CURSORS_ONLY'
COURSE = ROOT.parent / '期货学习资料/苏冰一二三期合集/1.第一期训练营课程（27集）'
SHANGHAI = ZoneInfo('Asia/Shanghai')
REQUESTS = (
    ('oi', 'OI2401', '5m', '2023-10-20 10:05'),
    ('cf', 'CF2401', '1d', '2023-10-17 15:00'),
    ('i', 'I2409', '1m', '2023-07-07 15:00'),
    ('i', 'I2409', '1m', '2023-07-10 15:00'),
    ('i', 'I2309', '1d', '2023-07-10 15:00'),
)
TERMS = [('oi', 'OI2401', date(2023, 10, 20)), ('cf', 'CF2401', date(2023, 10, 11)),
         ('cf', 'CF2401', date(2023, 10, 12)), ('cf', 'CF2401', date(2023, 10, 17))]


def encode(body):
    return json.dumps(_wire(body), sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(',', ':')).encode() + b'\n'


def _series(market, product, contract, frequency, end):
    cutoff = datetime.fromisoformat(end).replace(tzinfo=SHANGHAI)
    day = cutoff.date()
    header = dict(product=product, contract=contract, frequency=frequency, cutoff=cutoff, trading_day=day)
    try:
        listed = market.contract_lifecycle_start(symbol=product, contract=contract)
        header['listed'] = listed
        if day < listed:
            return dict(header, status='BEFORE_PHYSICAL_LISTING')
        identity = dict(symbol=product, contract=contract, frequency=BarFrequency(frequency))
        expected = market.expected_contract_replay_endpoints(**identity, trading_day=day, cutoff=cutoff)
        chunks = tuple(market.iter_contract_replay_chunks(**identity, through=day, cutoff=cutoff))
        if any(chunk.source_quality for chunk in chunks):
            return dict(header, status='SOURCE_QUALITY_UNPROVEN')
        bars = tuple(row for chunk in chunks for row in chunk.bars)
        if not expected or expected[-1] != (cutoff, day) or tuple((b.bar_end, b.trading_day) for b in bars) != expected:
            return dict(header, status='COVERAGE_CONFLICT', expected=len(expected), found=len(bars))
        proof = market.contract_source_evidence(**identity, before=cutoff + timedelta(microseconds=1))
        session = market.session_windows(symbol=product, trading_day=day)
        return dict(header, status='VERIFIED', rows=[b.as_record() for b in bars],
                    source_sha256=payload_hash(proof), endpoints_sha256=payload_hash(expected),
                    sessions=[dict(start=w.start, end=w.end) for w in session])
    except DATA_ERRORS as exc:
        return dict(header, status='DATA_INSUFFICIENT', diagnostic=safe_diagnostic(exc, product=product, stage='capital16'))


def _terms():
    # Dated terms, not proof of the historical receipt timestamp or posted account margin.
    keys = {(contract, day) for _, contract, day in TERMS}
    owners, terms, hashes = archive_days(ARCHIVE, {p for p, _, _ in TERMS}, {d for _, _, d in TERMS}, outgoing=keys)
    records = {}
    for product, contract, day in TERMS:
        key = f'{contract}:{day.isoformat()}'
        prior = dict(product=product, contract=contract, day=day, archived_rank1=owners.get((product, day)), known_at=None)
        dated = terms.get((contract, day))
        if dated is None:
            records[key] = dict(prior, status='DATED_EXECUTION_TERMS_UNAVAILABLE')
        else:
            facts, minimum, maximum = dated
            records[key] = dict(prior, status='DATED_ARCHIVE_ONLY', facts=asdict(facts), minimum=minimum, maximum=maximum)
    return records, hashes


def capture():
    from sqlalchemy import create_engine
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=120):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            series = [_series(market, *identity) for identity in REQUESTS]
    except SQLAlchemyError:
        raise SystemExit('CAPITAL16_CATALOG_UNAVAILABLE') from None
    finally:
        engine.dispose()
    terms, terms_hashes = _terms()
    body = dict(scope=SCOPE, series=series, terms=terms, terms_source_sha256=terms_hashes)
    return _wire(body)


def main():
    data = capture()
    raw = encode(data)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if not INPUT.exists():
        publish(INPUT, gzip.compress(raw, mtime=0))
    if gzip.decompress(INPUT.read_bytes()) != raw:
        raise ValueError('CAPITAL16_CAPTURE_ALREADY_DIFFERS')
    print('sha256', sha256(raw).hexdigest(), flush=True)
    for row in data['series']:
        print(row['contract'], row['frequency'], row['cutoff'], row['status'], len(row.get('rows', [])), row.get('listed'))
    print([(k, row['status']) for k, row in data['terms'].items()])


if __name__ == '__main__':
    main()
