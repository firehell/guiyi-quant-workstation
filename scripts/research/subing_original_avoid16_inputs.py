"""Append turnover only if the complete original training-day source identity is reproduced."""
from datetime import date
import gzip
from hashlib import sha256
import json
from pathlib import Path
import sys

from scripts.research import subing_original_short_course as source
from scripts.research import subing_original_account_witness as witness
from scripts.research import subing_original_clock_check as clock
from scripts.research.subing_original_batch6 import publish

OUT = Path(__file__).resolve().parents[2] / 'output/subing-original-evidence-16/opening'
PATH = OUT / 'turnover.json.gz'


def collect(market):
    _, training = clock.training_report()
    result = []
    for row in training['minute_days']:
        if (row['status'], row['rank1'], row['product'], row['contract']) != ('VERIFIED', True, 'jm', 'JM2605'):
            raise ValueError('AVOID16_INPUT_SCOPE')
        day = date.fromisoformat(row['day'])
        frequency = source.BarFrequency.M1
        sessions = market.session_windows(symbol='jm', trading_day=day)
        expected = market.expected_contract_replay_endpoints(
            symbol='jm', contract='JM2605', frequency=frequency, trading_day=day, cutoff=sessions[-1].end, since=day)
        series = market.query_contract_trading_days(witness.ContractTradingDayQuery('jm', 'JM2605', frequency, day, day))
        witness.validate_series(series, product='jm', contract='JM2605', frequency=frequency, expected=expected)
        proof = source.payload_hash((series.request_identity, tuple(b.as_record() for b in series.bars)))
        if proof != row['source_sha256'] or len(series.bars) != row['count']:
            raise ValueError('AVOID16_MDS_ARCHIVE_MISMATCH')
        result.append(dict(day=row['day'], source=proof, rows=[
            [b.bar_end.isoformat(), str(b.turnover) if b.turnover is not None else None] for b in series.bars]))
    return result


def capture():
    config, _ = source.load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(config['GUIYI_CANONICAL_DATA_ROOT'])
    engine = source.create_engine(source.normalize_database_url(config['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with source.Session(engine, autoflush=False) as db, source.readonly_transaction(db, timeout_seconds=90):
            market = source.MarketDataService(source.MarketCatalog(db, root), source.CanonicalMonthlyStore(root))
            return collect(market)
    finally:
        engine.dispose()


if __name__ == '__main__':
    if sys.argv[1:] != ['--capture']:
        sys.exit('Expected --capture')
    try:
        payload = json.dumps(capture(), sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
    except source.SQLAlchemyError:
        sys.exit('AVOID16_CATALOG_UNAVAILABLE')
    except source.MarketDataError as exc:
        sys.exit(f'AVOID16_MDS {exc.code}')
    PATH.parent.mkdir(parents=True, exist_ok=True)
    if not PATH.exists():
        publish(PATH, gzip.compress(payload, mtime=0))
    if gzip.decompress(PATH.read_bytes()) != payload:
        sys.exit('AVOID16_ARCHIVE_DRIFT')
    print(sha256(payload).hexdigest())
