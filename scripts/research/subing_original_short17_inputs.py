"""Capture only the approved JM2405 lesson prefix from read-only local MDS."""
from hashlib import sha256
import gzip
import json
from pathlib import Path
import sys

from scripts.research import subing_original_course14_inputs as previous

OUTPUT = previous.OUT.parent / 'subing-original-evidence-17/short'
MARKET = OUTPUT / 'lesson-market.json.gz'
REQUESTS = (
    ('jm', 'JM2405', '5m', '2024-01-04 09:35'),
    ('jm', 'JM2405', '15m', '2024-01-04 09:30'),
)


def encode(value):
    return json.dumps(previous.source._wire(value), ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(',', ':')).encode() + b'\n'


def capture():
    source = previous.source
    config, _ = source.load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(config['GUIYI_CANONICAL_DATA_ROOT'])
    engine = source.create_engine(source.normalize_database_url(config['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with source.Session(engine, autoflush=False) as db, source.readonly_transaction(db, timeout_seconds=90):
            market = source.MarketDataService(source.MarketCatalog(db, root), source.CanonicalMonthlyStore(root))
            return [previous.read(market, *args) for args in REQUESTS]
    finally:
        engine.dispose()


if __name__ == '__main__':
    if sys.argv[1:] != ['--capture']:
        sys.exit('expected --capture')
    try:
        raw = encode(capture())
    except previous.source.SQLAlchemyError:
        sys.exit('SHORT17_LOCAL_CATALOG_READ_FAILED')
    except previous.source.MarketDataError as exc:
        sys.exit(f'SHORT17_MDS_READ_FAILED {exc.code}')
    OUTPUT.mkdir(parents=True, exist_ok=True)
    if not MARKET.exists():
        previous.publish(MARKET, gzip.compress(raw, mtime=0))
    if gzip.decompress(MARKET.read_bytes()) != raw:
        sys.exit('SHORT17_LESSON_INPUT_CHANGED')
    print(sha256(raw).hexdigest())
