"""Capture authorized JM physical 5m/15m prefixes via local read-only MDS."""
from datetime import date, timedelta
import gzip
from hashlib import sha256
import json
from pathlib import Path
import re
import sys

from app.market_data.actual_dominant_research import ActualDominantResearchSegmentLoader
from app.market_data.aggregation import expected_intraday_ends
from app.market_data.coverage_source import DatabaseCoverageSource
from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_original_short_course as source
from scripts.research.subing_original_batch6 import publish

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-original-evidence-21/five'
MARKET = OUTPUT / 'market.json.gz'
PROTOCOL = ROOT / 'docs/research/subing-original-short21-protocol.md'
PROTOCOL_SHA = '06c2d3183a9ddcad2bd4b61b75d082409bb149b327b265c723fa36540de0f277'
SINCE, THROUGH = date(2023, 1, 1), date(2025, 12, 31)
FREQUENCIES = ('5m', '15m')
FIELDS = ('bar_end', 'trading_day', 'open', 'high', 'low', 'close', 'volume')


def encode(value):
    return json.dumps(_wire(value), sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(',', ':')).encode() + b'\n'


def digest(raw):
    return sha256(raw).hexdigest()


def days_since(since, through):
    return tuple(since + timedelta(days=i) for i in range((through - since).days + 1))


def _code(value):
    return value if isinstance(value, str) and re.fullmatch('[A-Z0-9_]+', value) else 'SOURCE_UNAVAILABLE'


def _read(market, owner, frequency, days, sessions):
    through = days[-1]
    cutoff = sessions[through][-1].end
    base = dict(frequency=frequency, cutoff=cutoff,
                owned_expected=sum(len(expected_intraday_ends(sessions[d], frequency)) for d in days), rows=[])
    if not SINCE <= days[0] <= through <= THROUGH:
        raise ValueError('FIVE21_MARKET_WINDOW')
    args = dict(symbol='jm', contract=owner.contract, frequency=source.BarFrequency(frequency))
    try:
        chunks = tuple(market.iter_actual_dominant_owner_replay_chunks(
            symbol='jm', owner=owner, frequency=args['frequency'], through=through, cutoff=cutoff))
        if any(chunk.source_quality for chunk in chunks):
            return dict(base, status='DATA_INSUFFICIENT', code='SOURCE_QUALITY_UNPROVEN')
        bars = tuple(bar for chunk in chunks for bar in chunk.bars)
        actual = tuple((bar.bar_end, bar.trading_day) for bar in bars)
        expected = market.expected_contract_replay_endpoints(**args, trading_day=through, cutoff=cutoff)
        owned_expected = tuple((end, day) for day in days for end in expected_intraday_ends(sessions[day], frequency))
        if actual != expected or tuple(pair for pair in actual if pair[1] >= days[0]) != owned_expected:
            return dict(base, status='DATA_INSUFFICIENT', code='COMPLETE_PREFIX_OR_OWNER_ENDPOINTS_UNPROVEN')
        proof = market.contract_source_evidence(**args, before=cutoff + timedelta(microseconds=1))
        rows = tuple(tuple(getattr(bar, name) for name in FIELDS) for bar in bars)
        return dict(base, status='VERIFIED', rows=rows, endpoints_sha256=payload_hash(expected),
                    rows_sha256=payload_hash(rows), source_sha256=payload_hash(proof))
    except source.MarketDataError as error:
        return dict(base, status='DATA_INSUFFICIENT', code=_code(error.code), reason=_code(error.reason))


def collect(market):
    if digest(PROTOCOL.read_bytes()) != PROTOCOL_SHA:
        raise ValueError('FIVE21_PROTOCOL_DRIFT')
    calendar = tuple(tuple(row) for row in market.calendar_day_facts(symbol='jm', since=SINCE, through=THROUGH))
    if tuple(day for day, _ in calendar) != days_since(SINCE, THROUGH) or any(type(opened) is not bool for _, opened in calendar):
        raise ValueError('FIVE21_INCOMPLETE_CALENDAR')
    opened = tuple(day for day, is_open in calendar if is_open)
    sessions = {day: tuple(market.session_windows(symbol='jm', trading_day=day)) for day in opened}
    if any(not windows for windows in sessions.values()):
        raise ValueError('FIVE21_SESSION_MISSING')
    owners = ActualDominantResearchSegmentLoader(market).owner_segments(symbol='jm', since=SINCE, through=THROUGH)
    segments, seen = [], []
    for owner in owners:
        dates = tuple(day for day in opened if owner.start_trading_day <= day <= owner.end_trading_day)
        if not dates:
            continue
        periods = [_read(market, owner, frequency, dates, sessions) for frequency in FREQUENCIES]
        segments.append(dict(contract=owner.contract, since=dates[0], through=dates[-1], days=dates, series=periods))
        seen.extend(dates)
        print(owner.contract, str(dates[0]), str(dates[-1]), [(p['frequency'], p['status'], len(p['rows'])) for p in periods], flush=True)
        market.release_decoded_read_caches()
    if tuple(seen) != opened:
        raise ValueError('FIVE21_RANK1_CALENDAR_COVERAGE')
    return dict(protocol_sha256=PROTOCOL_SHA, product='jm', window=(SINCE, THROUGH), fields=FIELDS,
                calendar=calendar, sessions={str(d): [(w.start, w.end) for w in v] for d, v in sessions.items()},
                segments=segments)


def capture():
    settings, _ = source.load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = source.create_engine(source.normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with source.Session(engine, autoflush=False) as db, source.readonly_transaction(db, timeout_seconds=900):
            market = source.MarketDataService(source.MarketCatalog(db, root), source.CanonicalMonthlyStore(root))
            market.replay_coverage = DatabaseCoverageSource(db, ROOT / 'data/universe/product_window_starts.csv',
                                                          reuse_session_windows=True)
            return collect(market)
    finally:
        engine.dispose()


def save(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        publish(path, raw)
    if path.read_bytes() != raw:
        raise ValueError('FIVE21_ARCHIVE_DRIFT')


if __name__ == '__main__':
    if sys.argv[1:] != ['--capture']:
        sys.exit('expected --capture')
    try:
        payload = encode(capture())
    except source.SQLAlchemyError:
        sys.exit('FIVE21_LOCAL_CATALOG_READ_FAILED')
    except source.MarketDataError as exc:
        sys.exit('FIVE21_MDS_' + _code(exc.code))
    save(MARKET, gzip.compress(payload, mtime=0))
    print('SEALED', digest(payload), MARKET)
