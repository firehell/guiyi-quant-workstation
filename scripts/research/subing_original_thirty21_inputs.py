"""Freeze only the preregistered JM rank-1 history via local read-only MDS."""
from datetime import date, timedelta
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re

from app.market_data.catalog import CatalogError
from app.market_data.research_inputs import safe_diagnostic
from scripts.research import subing_original_short_course as source
from scripts.research.subing_original_batch6 import publish


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'output/subing-original-evidence-21/thirty'
MARKET = OUT / 'market.json.gz'
MARKET_SHA = '941a2bae5b4097c3f73ad02c90fed57fece8a8ddd33b694992fc8ff62566e48f'
PROTOCOL = ROOT / 'docs/research/subing-original-short21-protocol.md'
PROTOCOL_SHA = '06c2d3183a9ddcad2bd4b61b75d082409bb149b327b265c723fa36540de0f277'
BEGIN, END = date(2023, 1, 1), date(2025, 12, 31)
DAYS_FROM = date(2022, 12, 15)
FREQUENCIES = ('30m', '1d')


def encode(value):
    return json.dumps(source._wire(value), ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(',', ':')).encode() + b'\n'


def digest(value):
    return sha256(encode(value)).hexdigest()


def verify_protocol():
    if sha256(PROTOCOL.read_bytes()).hexdigest() != PROTOCOL_SHA:
        raise ValueError('THIRTY21_PREREGISTRATION_DRIFT')


def calendar(market):
    days = market.calendar_day_facts(symbol='jm', since=DAYS_FROM, through=END)
    expected = tuple(DAYS_FROM + timedelta(days=i) for i in range((END - DAYS_FROM).days + 1))
    if tuple(day for day, _ in days) != expected:
        raise ValueError('THIRTY21_CALENDAR_GAP')
    owned = tuple(day for day, is_open in days if day >= BEGIN and is_open)
    rows = market.main_contracts(symbol='jm', since=BEGIN, through=END)
    if (tuple(sorted(row.trade_date for row in rows)) != owned
            or any(row.symbol != 'jm' or re.fullmatch(r'JM\d{2}(?:0[1-9]|1[0-2])', row.contract) is None
                   for row in rows)):
        raise ValueError('THIRTY21_RANK1_GAP_OR_CONFLICT')
    return tuple((day, is_open) for day, is_open in days), sorted((row.trade_date, row.contract) for row in rows)


def _block(market, contract, frequency, through):
    identity = dict(symbol='jm', contract=contract, frequency=source.BarFrequency(frequency))
    rows, endpoints, gaps, issue, cutoff = [], [], [], None, None
    try:
        cutoff = max(window.end for window in market.session_windows(symbol='jm', trading_day=through))
        expected = market.expected_contract_replay_endpoints(**identity, trading_day=through, cutoff=cutoff)
        endpoints = [(at.isoformat(), str(day)) for at, day in expected]
        proof = market.contract_source_evidence(**identity, before=cutoff + timedelta(microseconds=1))
        for chunk in market.iter_contract_replay_chunks(**identity, through=through, cutoff=cutoff):
            rows.extend([b.bar_end.isoformat(), str(b.trading_day), str(b.open), str(b.high),
                         str(b.low), str(b.close), str(b.volume)] for b in chunk.bars)
            gaps.extend((g.bar_end.isoformat(), str(g.trading_day)) for g in chunk.source_quality)
    except (source.MarketDataError, CatalogError) as exc:
        issue = safe_diagnostic(exc, product='jm', stage='THIRTY21_PHYSICAL_PREFIX')
        proof = None
    actual = [tuple(row[:2]) for row in rows]
    complete = (bool(endpoints) and endpoints[-1] == (cutoff.isoformat(), str(through))
                and sorted(actual + gaps) == endpoints and not gaps and issue is None)
    if not complete and issue is None:
        issue = {'code': 'THIRTY21_ENDPOINT_OR_QUALITY_GAP', 'quality_gaps': len(gaps)}
    missing = sorted(set(endpoints) - set(actual)) if not complete else []
    return dict(contract=contract, frequency=frequency, through=str(through),
                cutoff=cutoff.isoformat() if cutoff else None,
                status='COMPLETE' if complete else 'INCOMPLETE', issue=issue,
                proof_sha256=digest(proof) if proof else None, missing=missing,
                rows=rows, rows_sha256=digest(rows), endpoints_sha256=digest(endpoints),
                expected_rows=len(endpoints))


def capture_from(market):
    days, rank1 = calendar(market)
    last_owned = {contract: day for day, contract in rank1}
    return dict(protocol_sha256=PROTOCOL_SHA, scope='LOCAL_READONLY_CANONICAL_JM',
                calendar=days, rank1=rank1,
                blocks=[_block(market, contract, frequency, last_owned[contract])
                        for contract in sorted(last_owned) for frequency in FREQUENCIES])


def capture():
    verify_protocol()
    config, _ = source.load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    canonical = Path(config['GUIYI_CANONICAL_DATA_ROOT'])
    engine = source.create_engine(source.normalize_database_url(config['DATABASE_URL']),
                                  connect_args={'connect_timeout': 5})
    try:
        with source.Session(engine, autoflush=False) as db, source.readonly_transaction(db, timeout_seconds=90):
            return capture_from(source.MarketDataService(source.MarketCatalog(db, canonical),
                                                        source.CanonicalMonthlyStore(canonical)))
    finally:
        engine.dispose()


def load():
    verify_protocol()
    raw = gzip.decompress(MARKET.read_bytes())
    if sha256(raw).hexdigest() != MARKET_SHA:
        raise ValueError('THIRTY21_MARKET_ARCHIVE_DRIFT')
    return json.loads(raw), MARKET_SHA


def sealed_write(path, raw, *, compressed=False):
    data = gzip.compress(raw, mtime=0) if compressed else raw
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        publish(path, data)
    existing = path.read_bytes()
    if (gzip.decompress(existing) if compressed else existing) != raw:
        raise ValueError('THIRTY21_ARTIFACT_DRIFT ' + path.name)
    print(sha256(raw).hexdigest(), path)


if __name__ == '__main__':
    import sys

    if sys.argv[1:] != ['--capture']:
        sys.exit('expected --capture')
    try:
        sealed_write(MARKET, encode(capture()), compressed=True)
    except source.SQLAlchemyError:
        sys.exit('THIRTY21_LOCAL_CATALOG_UNAVAILABLE')
    except (source.MarketDataError, CatalogError) as error:
        sys.exit(encode(safe_diagnostic(error, product='jm', stage='THIRTY21_CAPTURE')).decode())
