"""Read only the physical contract prefixes identified in the two course videos."""
from __future__ import annotations

from datetime import timedelta
import gzip
import json
from pathlib import Path
import sys

from scripts.research import subing_original_short_course as source
from scripts.research.subing_original_batch6 import publish

OUT = Path(__file__).resolve().parents[2] / 'output/subing-original-evidence-14'
INPUT = OUT / 'classroom.json.gz'
EXIT_INPUT = OUT / 'lc2401.json.gz'
EXIT_REQUEST = ('lc', 'LC2401', '1d', '2023-10-11 15:00')
REQUESTS = (
    ('i', 'I2309', '5m', '2023-07-28 09:50'),
    ('i', 'I2309', '15m', '2023-07-28 09:45'),
    ('sa', 'SA2309', '15m', '2023-07-10 09:15'),
    ('lc', 'LC2407', '15m', '2023-12-06 10:00'),
    ('lc', 'LC2407', '1d', '2023-12-07 15:00'),
)


def read(market, symbol, contract, frequency, end):
    cutoff = source._time(end)
    identity = dict(symbol=symbol, contract=contract, frequency=source.BarFrequency(frequency))
    expected = market.expected_contract_replay_endpoints(**identity, trading_day=cutoff.date(), cutoff=cutoff)
    chunks = tuple(market.iter_contract_replay_chunks(**identity, through=cutoff.date(), cutoff=cutoff))
    if any(chunk.source_quality for chunk in chunks):
        raise ValueError('COURSE14_SOURCE_QUALITY')
    bars = tuple(b for chunk in chunks for b in chunk.bars)
    if (not expected or expected[-1] != (cutoff, cutoff.date())
            or tuple((b.bar_end, b.trading_day) for b in bars) != expected):
        raise ValueError('COURSE14_INCOMPLETE_SERIES')
    proof = market.contract_source_evidence(**identity, before=cutoff + timedelta(microseconds=1))
    data = [[b.bar_end.isoformat(), b.trading_day.isoformat(), str(b.open), str(b.high), str(b.low),
             str(b.close), str(b.volume)] for b in bars]
    return dict(contract=contract, frequency=frequency, end=end, proof_sha256=source.payload_hash(proof),
                rows=data, endpoints_sha256=source.payload_hash([row[:2] for row in data]))


def collect(*, exit_example=False):
    config, _ = source.load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(config['GUIYI_CANONICAL_DATA_ROOT'])
    engine = source.create_engine(source.normalize_database_url(config['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with source.Session(engine, autoflush=False) as db, source.readonly_transaction(db, timeout_seconds=90):
            market = source.MarketDataService(source.MarketCatalog(db, root), source.CanonicalMonthlyStore(root))
            return [read(market, *args) for args in ((EXIT_REQUEST,) if exit_example else REQUESTS)]
    finally:
        engine.dispose()


if __name__ == '__main__':
    if sys.argv[1:] not in ([], ['--exit-example']):
        sys.exit('Expected --exit-example or no arguments')
    extra = bool(sys.argv[1:])
    path = EXIT_INPUT if extra else INPUT
    try:
        raw = json.dumps(collect(exit_example=extra), sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
    except source.SQLAlchemyError:
        sys.exit('COURSE14_CATALOG_UNAVAILABLE')
    except source.MarketDataError as exc:
        sys.exit(f'COURSE14_MDS {exc.code}')
    OUT.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if gzip.decompress(path.read_bytes()) != raw:
            sys.exit('COURSE14_INPUT_CHANGED')
    else:
        publish(path, gzip.compress(raw, mtime=0))
    print(source.payload_hash(json.loads(raw)))
