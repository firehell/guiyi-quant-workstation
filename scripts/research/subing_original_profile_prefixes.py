"""Capture continuous pullback and structure facts from the exact first-fold tape."""

from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_recent_structure as structure
from guiyi_quant.indicators import subing_price
from guiyi_quant.trading_universe import TRADING_PRODUCTS

from scripts.research import subing_phase2_signals as signals
from scripts.research.subing_original_feature_profiles import PREFIX_VERSION, ROOT, read_training
from scripts.research.subing_phase2_signal_study import candidate_identity, load_tape, threshold_cells

def prefix_facts(frames):
    facts = {}
    previous_block = None
    seen_blocks = set()
    for frame in frames:
        block = frame.segment_id, frame.frequency
        if block != previous_block:
            if block in seen_blocks:
                raise ValueError('PROFILE_PREFIX_BLOCK_NOT_CONTIGUOUS')
            seen_blocks.add(block)
            previous_block = block
            pullback = subing_price.PullbackState(frame.contract, side='LONG')
            rebound = subing_price.PullbackState(frame.contract, side='SHORT')
            swings = structure.State(frame.contract)
        identity = dict(contract=frame.contract, bar_end=frame.bar_end)
        prices = dict(high=frame.high, low=frame.low, close=frame.close)
        context = dict(ema21=frame.ema21, atr14=frame.atr14, trend_direction=frame.trend_direction)
        pullback, long_fact = subing_price.observe(pullback, **identity, **prices, **context)
        rebound, short_fact = subing_price.observe(rebound, **identity, **prices, **context, side='SHORT')
        swings, swing_fact = structure.step(swings, structure.Bar(frame.bar_end, **prices), contract=frame.contract)
        if frame.owned and frame.cross in ('GOLDEN', 'DEATH'):
            event_id = f'{frame.segment_id}:{frame.frequency}:{frame.bar_end.isoformat()}'
            price_fact = long_fact if frame.cross == 'GOLDEN' else short_fact
            price_fields = ('touch', 'qualified_hold', 'breakout', 'breakout_source', 'armed_at', 'armed_high', 'reason')
            facts[event_id] = {'pullback_or_rebound': {name: price_fact[name] for name in price_fields},
                               'structure': swing_fact}
    return facts


def capture(training_directory):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    training, _ = read_training(training_directory)
    if candidate_identity() != training['candidate_code']:
        raise ValueError('PROFILE_PREFIX_TRAINING_CODE_CHANGED')
    paths = [Path(__file__), Path(subing_price.__file__), Path(structure.__file__)]
    code = {str(path.resolve().relative_to(ROOT)): sha256(path.read_bytes()).hexdigest() for path in paths}
    settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    rows = {}
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=300):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            thresholds = threshold_cells(training)
            for product in TRADING_PRODUCTS:
                tape = load_tape(market, product)
                source_hash = payload_hash(tape.evidence)
                if source_hash != payload_hash(training['training_source'][product]):
                    raise ValueError(f'PROFILE_PREFIX_SOURCE_CHANGED {product}')
                events = signals.classify_events(tape.frames, thresholds)
                event_hash = payload_hash([asdict(event) for event in events])
                if event_hash != training['event_hashes'][product]:
                    raise ValueError(f'PROFILE_PREFIX_EVENTS_CHANGED {product}')
                facts = prefix_facts(tape.frames)
                if facts.keys() != {event.event_id for event in events}:
                    raise ValueError(f'PROFILE_PREFIX_ANCHORS_CHANGED {product}')
                counts = dict(Counter(frame.frequency for frame in tape.frames))
                rows[product] = {'events': facts, 'event_hash': event_hash, 'source_hash': source_hash,
                                 'continuous_frames': counts}
                print(product.upper(), sum(counts.values()), len(facts), flush=True)
                market.release_decoded_read_caches()
    finally:
        engine.dispose()
    if (any(sha256((ROOT / path).read_bytes()).hexdigest() != digest for path, digest in code.items())
            or candidate_identity() != training['candidate_code']):
        raise ValueError('PROFILE_PREFIX_CODE_CHANGED')
    result = {'version': PREFIX_VERSION, 'frequencies': signals.FREQUENCIES, 'training_hash': training['training_hash'],
              'factor_versions': {'price': subing_price.VERSION, 'structure': structure.VERSION},
              'code': code, 'products': rows}
    return {**result, 'prefix_hash': payload_hash(result)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--training', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('output already exists')
    try:
        result = capture(args.training)
        with args.output.open('x', encoding='utf-8') as stream:
            json.dump(_wire(result), stream, ensure_ascii=False, allow_nan=False)
            stream.write('\n')
    except Exception as exc:
        print('PROFILE_PREFIX_CAPTURE_FAILED', type(exc).__name__, getattr(exc, 'code', ''), flush=True)
        raise SystemExit(2) from None
    print('PROFILE_PREFIX_CAPTURED', result['prefix_hash'], flush=True)


if __name__ == '__main__':
    main()
