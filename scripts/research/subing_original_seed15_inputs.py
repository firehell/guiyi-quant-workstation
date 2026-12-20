"""Capture the exact opened S03 first-fold physical prefixes through MDS (read-only)."""
from __future__ import annotations

import argparse
from dataclasses import asdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research import subing_phase2_signals as signals
from scripts.research.subing_original_feature_profiles import read_training
from scripts.research.subing_original_short_inputs import TRAINING, TRAINING_SHA256
from scripts.research.subing_phase2_signal_study import TRAIN, candidate_identity, load_tape, threshold_cells


ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-original-evidence-15/seed'
POLICY = 'subing_original_seed15_physical_prefix_v1'
FIELDS = ('bar_end', 'trading_day', 'open', 'high', 'low', 'close', 'volume', 'dif', 'dea', 'histogram',
          'cross', 'crossing_height', 'owned', 'bar_index')


def _encoded(data):
    return json.dumps(_wire(data), ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()


def _publish(path, raw):
    if path.exists():
        if path.read_bytes() != raw:
            raise ValueError(f'SEED15_ARCHIVE_ALREADY_DIFFERS {path.name}')
        return
    temporary = path.with_suffix(path.suffix + '.tmp')
    with temporary.open('xb') as stream:
        stream.write(raw)
    temporary.replace(path)


def pack(tape, training):
    product = tape.product
    declared = training['training_source'][product]

    def key(row):
        return row['segment_id'], row['frequency']

    original, current = {key(item): item for item in declared}, {key(item): item for item in tape.evidence}
    if len(original) != len(declared) or len(current) != len(tape.evidence):
        raise ValueError('SEED15_REPEAT_SOURCE')
    issues = []
    confirmed = {}
    for identity in sorted(original.keys() | current.keys()):
        was, now = original.get(identity), current.get(identity)
        if was is None or now is None or payload_hash(was) != payload_hash(now) or now['status'] != 'VERIFIED':
            issues.append(dict(segment_id=identity[0], frequency=identity[1], status='PREFIX_NOT_PROVEN',
                               archived=was, readback=now))
        else:
            confirmed[identity] = now
    if not issues:
        events = signals.classify_events(tape.frames, threshold_cells(training))
        event_hash = payload_hash([asdict(event) for event in events])
        if event_hash != training['event_hashes'][product]:
            raise ValueError(f'SEED15_BASELINE_MARKET_DRIFT {product}')
    else:
        event_hash = None
    grouped = {identity: [] for identity in confirmed}
    for frame in tape.frames:
        identity = frame.segment_id, frame.frequency
        if identity in grouped:
            if (frame.product != product or frame.contract != confirmed[identity]['contract']
                    or frame.confirmed_at != frame.bar_end):
                raise ValueError('SEED15_PHYSICAL_BAR_IDENTITY')
            grouped[identity].append(tuple(getattr(frame, field) for field in FIELDS))
    blocks = [dict(source=confirmed[key_], rows=rows) for key_, rows in grouped.items()]
    return _wire(dict(policy=POLICY, product=product, window=TRAIN, training_hash=TRAINING_SHA256, fields=FIELDS,
                      source_hash=payload_hash(declared), event_hash=event_hash, blocks=blocks, gaps=issues))


def save(data, output):
    product = data['product']
    payload = _encoded(data)
    archive = gzip.compress(payload, mtime=0)
    _publish(output / f'{product}.json.gz', archive)
    digest = dict(archive_sha256=sha256(archive).hexdigest(), payload_sha256=sha256(payload).hexdigest())
    _publish(output / f'{product}.seal.json', _encoded(digest) + b'\n')
    return digest


def read_product(product, output=OUTPUT):
    if product not in TRADING_PRODUCTS:
        raise ValueError('SEED15_PRODUCT_SCOPE')
    archive = (output / f'{product}.json.gz').read_bytes()
    seal = json.loads((output / f'{product}.seal.json').read_bytes())
    if sha256(archive).hexdigest() != seal['archive_sha256']:
        raise ValueError('SEED15_ARCHIVE_DIGEST')
    raw = gzip.decompress(archive)
    if sha256(raw).hexdigest() != seal['payload_sha256']:
        raise ValueError('SEED15_PAYLOAD_DIGEST')
    data = json.loads(raw)
    if (data['product'], data['training_hash'], data['policy'], tuple(data['fields']), tuple(data['window'])) != (
            product, TRAINING_SHA256, POLICY, FIELDS, tuple(map(str, TRAIN))):
        raise ValueError('SEED15_ARCHIVE_SCOPE')
    return data, seal


def seal_scope(output=OUTPUT):
    seals = {product: read_product(product, output)[1] for product in TRADING_PRODUCTS}
    raw = _encoded(seals) + b'\n'
    _publish(output / 'inputs-seal.json', raw)
    return sha256(raw).hexdigest()


def capture(products=TRADING_PRODUCTS):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.coverage_source import DatabaseCoverageSource
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    training, _ = read_training(TRAINING)
    if candidate_identity() != training['candidate_code'] or training['training_hash'] != TRAINING_SHA256:
        raise ValueError('SEED15_CANDIDATE_SOURCE_DRIFT')
    settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    OUTPUT.mkdir(parents=True, exist_ok=True)
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=900):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            market.replay_coverage = DatabaseCoverageSource(db, ROOT/'data/universe/product_window_starts.csv',
                                                          reuse_session_windows=True)
            for product in products:
                start = monotonic()
                data = pack(load_tape(market, product), training)
                identity = save(data, OUTPUT)
                print(product, sum(len(b['rows']) for b in data['blocks']), len(data['gaps']),
                      f'{monotonic() - start:.2f}s', identity['archive_sha256'], flush=True)
                market.release_decoded_read_caches()
    finally:
        engine.dispose()
    if all((OUTPUT / f'{product}.seal.json').is_file() for product in TRADING_PRODUCTS):
        print('sealed', seal_scope(), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('products', nargs='*')
    args = parser.parse_args()
    if any(item not in TRADING_PRODUCTS for item in args.products) or len(set(args.products)) != len(args.products):
        parser.error('invalid product scope')
    capture(tuple(args.products) or TRADING_PRODUCTS)
