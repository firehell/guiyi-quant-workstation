"""Rebuild and replay the opened 2023 first-fold Original portfolio signals."""

from __future__ import annotations

import argparse
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_data.catalog import MarketCatalog
from app.market_data.market_data_service import MarketDataService
from app.market_data.research_inputs import _wire, payload_hash
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import load_private_readonly_settings
from guiyi_quant.subing_original.entry import DailyBackground, EntryObservation
from guiyi_quant.subing_original_feature_review_v2 import ChartScope
from guiyi_quant.subing_original_learned_entry import OUTPUT_CONTRACT, load_entry_model
from guiyi_quant.subing_original_portfolio_signals import POLICY, CrossEvent, evaluate_same_clock
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research.subing_original_batch6 import publish
from scripts.research.subing_original_feature_profiles import ROOT, SIDES, read_events, read_training
from scripts.research.subing_original_roll_check import COVERAGE, INVENTORY, PINNED, WITNESS
from scripts.research.subing_original_short_inputs import TRAINING, TRAINING_SHA256, _prior_open_days
from scripts.research.subing_phase2_signal_study import TRAIN, candidate_identity, load_tape


OUTPUT = ROOT / 'output/subing-original-integrated-11/portfolio'
MODEL = ROOT / 'output/subing-original-entry-study-v2/model.json'
MODEL_FILE_SHA = '109a56300bea5b2123381d9c293a1233c94f2dcf3d252fdf0253973b1ff4e41b'
MODEL_SHA = '7378c15825633d1e34b4a792ac3b4ff90d383c7024e6c08b7322104312b48938'
ROLLS = ROOT / 'output/subing-original-roll-check/verified-2023.json'
ROLL_SHA = '69a39ba46c8f78de0754c6a5fa8cb365621a054b057b1bad7078cec8fc8d3c23'
JM_TRAINING = ROOT / 'output/subing-original-training-chain/verified/report.json'
JM_TRAINING_SHA = '7ea2a3fd9db61f98f712c089f3b14ee26dd9eb621c98574f555eee3b1c95d63b'
JM_TAPE_SHA = '6b825a57b15ce7d6f0bd78e9a378d6157ac2412ec70e7b6f1d7c12f0de7af8a7'
INPUT_FILE = 'market.json.gz'
SEAL_FILE = 'market-seal.json'
REPORT_FILE = 'report.json.gz'
MARKET_SHA = '4c24bd49f9919c1e685f67ff162d6d7f3486ce8e6dafe26e9ef588cccfbdf4e6'
BAR_FIELDS = ('contract', 'trading_day', 'bar_end', 'confirmed_at', 'close', 'ema21', 'dif', 'dea', 'volume')


def _checked(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f'PORTFOLIO_ENTRY_SOURCE_DRIFT {path.name}')
    return raw


def _json(path, expected):
    return json.loads(_checked(path, expected))


def _id(frame):
    return f'{frame.segment_id}:{frame.frequency}:{frame.bar_end.isoformat()}'


def _row(frame):
    return _wire({**{k: getattr(frame, k) for k in BAR_FIELDS}, 'source_identity': _id(frame)})


def _capture_product(market, product, training):
    archived = read_events(TRAINING, product, training['event_hashes'][product], training['training_source'][product])
    tape = load_tape(market, product)
    provenance = payload_hash(tape.evidence)
    if tape.window != TRAIN or provenance != payload_hash(training['training_source'][product]):
        raise ValueError('PORTFOLIO_ENTRY_FIRST_FOLD_SOURCE_DRIFT')
    blocks = defaultdict(list)
    current = {}
    for frame in tape.frames:
        key = frame.segment_id, frame.frequency
        blocks[key].append(frame)
        if frame.owned and frame.cross in SIDES.values():
            current[_id(frame)] = key, len(blocks[key]) - 1
    if set(current) != {event['event_id'] for event in archived}:
        raise ValueError('PORTFOLIO_ENTRY_FIRST_FOLD_CROSS_SET_DRIFT')

    calendar = tuple((day, opened) for day, opened in market.catalog.calendar_days(
        product, min(frame.trading_day for frame in tape.frames), max(frame.trading_day for frame in tape.frames),
    ))
    predecessors = _prior_open_days(calendar)
    daily_clocks = {key: [row.confirmed_at for row in block] for key, block in blocks.items() if key[1] == '1d'}
    events = []
    for anchor in archived:
        identity = anchor['event_id']
        key, index = current[identity]
        signal = blocks[key][index]
        if _wire(asdict(signal)) != anchor['factor_frame']:
            raise ValueError('PORTFOLIO_ENTRY_FIRST_FOLD_CROSS_DRIFT')
        prior = blocks[key][index - 1] if index else None
        previous_day = predecessors.get(signal.trading_day)
        daily = None
        if signal.frequency != '1d' and previous_day is not None:
            day_key = signal.segment_id, '1d'
            last = bisect_left(daily_clocks.get(day_key, ()), signal.bar_end) - 1
            if last >= 0:
                known = blocks[day_key][last]
                if known.trading_day == previous_day:
                    daily = known
        gaps = []
        if prior is None or any(value is None for value in (signal.dif, signal.dea, prior.dif, prior.dea)):
            gaps.append('ADJACENT_CROSS_PREFIX_UNPROVEN')
        if prior is None or prior.volume <= 0:
            gaps.append('PREVIOUS_VOLUME_UNPROVEN_OR_ZERO')
        if signal.ema21 is None:
            gaps.append('LOCAL_EMA_UNPROVEN')
        if signal.frequency != '1d' and (daily is None or daily.ema21 is None):
            gaps.append('PRIOR_DAILY_BACKGROUND_UNPROVEN')
        events.append(_wire({
            'event_id': identity, 'product': product, 'contract': signal.contract, 'frequency': signal.frequency,
            'segment_id': signal.segment_id, 'side': anchor['side'], 'confirmed_at': signal.confirmed_at,
            'trading_day': signal.trading_day, 'current': _row(signal), 'previous': _row(prior) if prior else None,
            'prior_trading_day': previous_day, 'daily': _row(daily) if daily else None,
            'archived_height': signal.crossing_height, 'archived_volume_ratio': signal.volume_ratio, 'input_gaps': gaps,
        }))
    return events, _wire({
        'source_sha256': provenance, 'event_sha256': training['event_hashes'][product],
        'calendar_sha256': payload_hash(calendar), 'block_evidence': tape.evidence,
    })


def capture():
    training, _ = read_training(TRAINING)
    if training['training_hash'] != TRAINING_SHA256 or candidate_identity() != training['candidate_code']:
        raise ValueError('PORTFOLIO_ENTRY_FIRST_FOLD_IDENTITY')
    settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    events, sources = [], {}
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=240):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            schema = db.scalar(text('SELECT version_num FROM alembic_version'))
            for product in TRADING_PRODUCTS:
                rows, source = _capture_product(market, product, training)
                events.extend(rows)
                sources[product] = source
                market.release_decoded_read_caches()
                print(product, len(rows), flush=True)
    finally:
        engine.dispose()
    if len(events) != 4692:
        raise ValueError('PORTFOLIO_ENTRY_EVENT_COUNT')
    return _wire({
        'policy': POLICY, 'window': TRAIN, 'training_sha256': TRAINING_SHA256, 'catalog_schema': schema,
        'events': sorted(events, key=lambda e: (datetime.fromisoformat(e['confirmed_at']), e['event_id'])),
        'source_evidence': sources, 'clock': 'HISTORICAL_COMPLETED_ENDPOINT_PROXY',
    })


def _encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def seal(data, directory=OUTPUT):
    raw = gzip.compress(_encoded(data), mtime=0)
    lock = {'policy': POLICY, 'archive_sha256': sha256(raw).hexdigest(), 'payload_sha256': payload_hash(data)}
    if lock['archive_sha256'] != MARKET_SHA:
        raise ValueError('PORTFOLIO_ENTRY_MARKET_IDENTITY')
    directory.mkdir(parents=True, exist_ok=True)
    publish(directory / INPUT_FILE, raw)
    publish(directory / SEAL_FILE, _encoded(lock) + b'\n')
    return lock


def load(directory=OUTPUT):
    lock = json.loads((directory / SEAL_FILE).read_bytes())
    if lock['archive_sha256'] != MARKET_SHA:
        raise ValueError('PORTFOLIO_ENTRY_MARKET_IDENTITY')
    data = json.loads(gzip.decompress(_checked(directory / INPUT_FILE, MARKET_SHA)))
    if (
        lock['policy'] != data['policy'] or data['policy'] != POLICY or payload_hash(data) != lock['payload_sha256']
        or tuple(data['window']) != tuple(map(str, TRAIN)) or data['training_sha256'] != TRAINING_SHA256
        or len(data['events']) != 4692 or set(data['source_evidence']) != set(TRADING_PRODUCTS)
    ):
        raise ValueError('PORTFOLIO_ENTRY_MARKET_SEAL')
    return data, lock


def _decimal(value):
    return Decimal(str(value)) if value is not None else None


def _cross_event(raw):
    at, day = datetime.fromisoformat(raw['confirmed_at']), date.fromisoformat(raw['trading_day'])
    local, prev, higher = (raw[k] for k in ('current', 'previous', 'daily'))
    if (
        not TRAIN[0] <= day <= TRAIN[1]
        or (local['source_identity'], local['trading_day'], local['confirmed_at'], local['bar_end']) != (
            raw['event_id'], raw['trading_day'], raw['confirmed_at'], raw['confirmed_at'],
        )
        or any(row is not None and row['contract'] != raw['contract'] for row in (local, prev, higher))
    ):
        raise ValueError('PORTFOLIO_ENTRY_CROSS_PHYSICAL_OR_DATE')
    prior_day = date.fromisoformat(raw['prior_trading_day']) if raw['prior_trading_day'] else None
    daily = DailyBackground(
        higher['contract'], date.fromisoformat(higher['trading_day']), datetime.fromisoformat(higher['bar_end']),
        datetime.fromisoformat(higher['confirmed_at']), _decimal(higher['close']), _decimal(higher['ema21']),
        higher['source_identity'],
    ) if higher else None
    if daily is not None and (
        prior_day != daily.trading_day or not daily.trading_day < day
        or not daily.bar_end <= daily.confirmed_at < datetime.fromisoformat(local['bar_end'])
    ):
        raise ValueError('PORTFOLIO_ENTRY_DAILY_TIMING')
    observation = EntryObservation(
        raw['product'], raw['contract'], raw['frequency'], day, datetime.fromisoformat(local['bar_end']),
        datetime.fromisoformat(local['confirmed_at']), local['source_identity'], cross=SIDES[raw['side']],
        dif=_decimal(local['dif']), dea=_decimal(local['dea']), volume=_decimal(local['volume']),
        previous_volume=_decimal(prev['volume']) if prev else None,
        previous_bar_end=datetime.fromisoformat(prev['bar_end']) if prev else None,
        previous_confirmed_at=datetime.fromisoformat(prev['confirmed_at']) if prev else None,
        previous_source_identity=prev['source_identity'] if prev else None, prior_trading_day=prior_day, daily=daily,
        close=_decimal(local['close']), ema21=_decimal(local['ema21']),
        previous_dif=_decimal(prev['dif']) if prev else None, previous_dea=_decimal(prev['dea']) if prev else None,
    )
    return CrossEvent(
        raw['event_id'], ChartScope(raw['product'], raw['frequency'], raw['side']), raw['contract'], day, at,
        observation, _decimal(raw['archived_height']), _decimal(raw['archived_volume_ratio']), tuple(raw['input_gaps']),
    )


def _verify_rank1(event, sources):
    segments = sources[event['product']]['block_evidence']
    block = next((row for row in segments if row['segment_id'] == event['segment_id']
                  and row['frequency'] == event['frequency']), None)
    if (
        block is None or block['status'] != 'VERIFIED' or block['contract'] != event['contract']
        or not block['since'] <= event['trading_day'] <= block['through']
        or not datetime.fromisoformat(block['owned_first']) <= datetime.fromisoformat(event['confirmed_at'])
        <= datetime.fromisoformat(block['owned_last'])
        or any(
            row['source_identity'] != f'{event["segment_id"]}:{period}:{row["bar_end"]}'
            for key, period in (('current', event['frequency']), ('previous', event['frequency']), ('daily', '1d'))
            if (row := event[key]) is not None
        )
    ):
        raise ValueError('PORTFOLIO_ENTRY_PHYSICAL_OWNER_UNPROVEN')


def _shared_minute_intersection(run, days):
    """Read only existing physical minute records from both run tapes."""
    witness_rows = []
    shards = {}
    for part in ('prefix', 'suffix'):
        descriptor = run['journal'][part]
        name = descriptor['filename']
        if Path(name).name != name:
            raise ValueError('PORTFOLIO_ENTRY_WITNESS_TAPE_PATH')
        payload = gzip.decompress(_checked(WITNESS.parent / name, descriptor['file_sha256']))
        lines = payload.splitlines()
        if len(lines) != descriptor['count'] or sha256(payload).hexdigest() != descriptor['stream_sha256']:
            raise ValueError('PORTFOLIO_ENTRY_WITNESS_TAPE_INTEGRITY')
        witness_rows.extend(json.loads(line)['command'] for line in lines)
        shards[name] = descriptor['file_sha256']
    raw = _checked(JM_TRAINING.parent / 'account-tape.jsonl.gz', JM_TAPE_SHA)
    training = [json.loads(line) for line in gzip.decompress(raw).splitlines()]

    def market_minutes(commands):
        selected = {}
        for command in commands:
            if command['kind'] != 'MinuteBatch':
                continue
            for row in command['value']['rows']:
                bar = row['execution']['bar']
                if bar['product'] != 'jm' or bar['trading_day'] not in days:
                    continue
                at = datetime.fromisoformat(bar['bar_end'])
                if at in selected or not row['active_rank1'] or bar['physical_contract'] != 'JM2605':
                    raise ValueError('PORTFOLIO_ENTRY_SHARED_TAPE_IDENTITY')
                selected[at] = (bar, row['execution']['facts'])
        return selected

    shared, original = market_minutes(witness_rows), market_minutes(training)
    common = sorted(shared.keys() & original.keys())
    price_fields = ('open', 'high', 'low', 'close', 'volume')
    unequal_prices = sum(
        any(_decimal(shared[at][0][key]) != _decimal(original[at][0][key]) for key in price_fields) for at in common
    )
    term_fields = ('tick_size', 'multiplier', 'long_margin_ratio', 'short_margin_ratio', 'limit_up', 'limit_down')
    unequal_terms = sum(
        any(_decimal(shared[at][1][key]) != _decimal(original[at][1][key]) for key in term_fields) for at in common
    )
    return {
        'mode': 'PHYSICAL_MINUTE_FACTS_ONLY', 'witness_run': run['run_id'], 'witness_shards': shards,
        'training_tape_sha256': JM_TAPE_SHA, 'minutes_by_trading_day': Counter(shared[at][0]['trading_day'] for at in common),
        'only_in_witness': len(shared.keys() - original.keys()),
        'only_in_jm_training': len(original.keys() - shared.keys()),
        'unequal_ohlcv_minutes': unequal_prices, 'unequal_execution_term_minutes': unequal_terms,
    }


def account_preconditions():
    witness = _json(WITNESS, PINNED[WITNESS])
    coverage = _json(COVERAGE, PINNED[COVERAGE])
    inventory = _json(INVENTORY, PINNED[INVENTORY])
    rolls = _json(ROLLS, ROLL_SHA)
    jm = _json(JM_TRAINING, JM_TRAINING_SHA)
    days = tuple(witness['trading_days'])
    rank1 = witness['rank1_evidence']
    if (
        days != ('2026-02-04', '2026-02-05') or len(rank1) != 30
        or {(row['product'], row['day']) for row in rank1} != {
            (product, day) for product in TRADING_PRODUCTS for day in days
        }
        or any(not row['rank1'] or not row['source_sha256'] for row in rank1)
        or jm['mode'] != 'OPENED_TRAINING_REPLAY_ONLY' or jm['contract'] != 'JM2605'
        or tuple(jm['research_account_policy']['products']) != ('jm',)
    ):
        raise ValueError('PORTFOLIO_ENTRY_ACCOUNT_WITNESS_SCOPE')
    witness_overlap = [day for day in days if jm['since'] <= day <= jm['through']]
    signal_overlap = [day for day in days if str(TRAIN[0]) <= day <= str(TRAIN[1])]
    shared_run = next(r for r in witness['all_15_explicit_requests'] if r['run_id'].endswith('1000000-1-1'))
    minute_intersection = _shared_minute_intersection(shared_run, witness_overlap)
    if ({r['product'] for r in coverage['products']} != set(TRADING_PRODUCTS)
            or any((r['since'], r['through']) != tuple(map(str, TRAIN)) for r in coverage['products'])):
        raise ValueError('PORTFOLIO_ENTRY_ACCOUNT_COVERAGE_SCOPE')
    segments = [segment for product in coverage['products'] for segment in product['frequencies']['1m']]
    if any(segment['market_status'] != 'VERIFIED' for segment in segments):
        raise ValueError('PORTFOLIO_ENTRY_RANK1_MINUTES_UNPROVEN')
    return {
        'account_status': 'NOT_REACHED_NO_AUTONOMOUS_INTENTS',
        'shared_witness': {
            'trading_days': days, 'rank1_legs_by_day': rank1, 'minutes': sum(row['count'] for row in rank1),
            'mode': 'RECORDED_EXPLICIT_REQUESTS', 'sha256': PINNED[WITNESS],
            'run_ids': [run['run_id'] for run in witness['all_15_explicit_requests']],
            'intersection_with_2023_signals': signal_overlap,
            'intersection_with_opened_original_jm_training': {
                'days': witness_overlap, 'covered_products': ('jm',), 'other_products_with_original_training': (),
                'physical_contract': jm['contract'],
                'minute_days': [row for row in jm['minute_days'] if row['day'] in witness_overlap],
                'account_training_sha256': JM_TRAINING_SHA, 'minute_intersection': minute_intersection,
            },
        },
        'first_fold_market': {
            'rank1_execution_1m': sum(row['price_bars'] for row in segments),
            'rank1_product_days': sum(row['trading_day_count'] for row in segments),
            'rank1_physical_segments': len(segments), 'rank1_source_sha256': PINNED[COVERAGE],
            'rank1_order_max_unreported': sum(
                row['maximum_order_quantity_unreported'].get('rank1', 0) for row in inventory['products']
            ),
            'outgoing_order_max_unreported': sum(
                row['maximum_order_quantity_unreported'].get('outgoing', 0) for row in inventory['products']
            ),
            'execution_inventory_sha256': PINNED[INVENTORY],
            'roll_days': rolls['summary']['roll_days'], 'old_1m_missing': rolls['summary']['old_1m_marked_missing'],
            'roll_check_sha256': ROLL_SHA, 'dated_execution_terms_known_at_decision': 'UNVERIFIED',
            'missing_old_leg_blocks_only_owned_outgoing_obligation': True,
        },
        'unavailable_for_account': (
            'AUTONOMOUS_ORIGINAL_ENTRY_INTENTS', 'CONTEMPORANEOUS_ORIGINAL_SIZING_AND_STOP_FACTS',
            'AUTHORISED_COMPARABLE_PEER_ORDER_IF_FUNDING_INSUFFICIENT',
        ),
    }


def _verified_source(data):
    training, _ = read_training(TRAINING)
    if training['training_hash'] != data['training_sha256']:
        raise ValueError('PORTFOLIO_ENTRY_TRAINING_SHA')
    for product, evidence in data['source_evidence'].items():
        current = training['training_source'][product]
        if (payload_hash(current) != evidence['source_sha256'] or current != evidence['block_evidence']
                or training['event_hashes'][product] != evidence['event_sha256']):
            raise ValueError('PORTFOLIO_ENTRY_TRAINING_EVIDENCE_DRIFT')


def replay(directory=OUTPUT, *, expected_market_sha256=None):
    """Evaluate each archived cross once and show the account boundary at each clock."""
    data, lock = load(directory)
    if expected_market_sha256 not in (None, MARKET_SHA):
        raise ValueError('PORTFOLIO_ENTRY_MARKET_IDENTITY')
    _verified_source(data)
    model = load_entry_model(_json(MODEL, MODEL_FILE_SHA), expected_sha256=MODEL_SHA)
    grouped = defaultdict(list)
    ids = set()
    for row in data['events']:
        _verify_rank1(row, data['source_evidence'])
        event = _cross_event(row)
        if event.event_id in ids:
            raise ValueError('PORTFOLIO_ENTRY_DUPLICATE_EVENT')
        ids.add(event.event_id)
        grouped[event.confirmed_at].append(event)
    clocks = tuple(evaluate_same_clock(model, tuple(batch)) for _, batch in sorted(grouped.items()))
    by_scope = defaultdict(Counter)
    for clock in clocks:
        for result in clock.events:
            key = f'{result.scope.product}:{result.scope.frequency}:{result.scope.side}'
            by_scope[key][result.account_reason] += 1
    if len(by_scope) != 90:
        raise ValueError('PORTFOLIO_ENTRY_DIRECTION_GROUP_COUNT')
    rows = [result for clock in clocks for result in clock.events]
    return _wire({
        'policy': POLICY, 'window': TRAIN, 'clock': data['clock'], 'training_sha256': TRAINING_SHA256,
        'market_archive_sha256': lock['archive_sha256'], 'model_sha256': MODEL_SHA,
        'model_file_sha256': MODEL_FILE_SHA, 'model_output_contract': OUTPUT_CONTRACT, 'blind_score': None,
        'account_preconditions': account_preconditions(),
        'summary': {
            'events': len(rows), 'groups': len(by_scope), 'same_clock_batches': len(clocks),
            'multi_event_batches': sum(len(clock.events) > 1 for clock in clocks),
            'multi_product_batches': sum(len({result.scope.product for result in clock.events}) > 1 for clock in clocks),
            'learned_statuses': Counter(row.learned.status for row in rows),
            'account_statuses': Counter(row.account_status for row in rows),
            'account_reasons': Counter(row.account_reason for row in rows),
            'strict_short': Counter(row.strict_short.status for row in rows if row.strict_short),
            'input_gaps': Counter(gap for row in rows for gap in row.input_gaps),
            'ranking': Counter(clock.ranking_reason for clock in clocks),
            'account_ranking_invocations': 0, 'autonomous_intents': 0, 'account_orders': 0, 'account_fills': 0,
        },
        'groups': dict(by_scope), 'clocks': [asdict(clock) for clock in clocks],
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', action='store_true')
    args = parser.parse_args()
    if args.capture:
        if (OUTPUT / INPUT_FILE).exists() or (OUTPUT / SEAL_FILE).exists():
            parser.error('The market evidence seal already exists')
        print(seal(capture()), flush=True)
    else:
        result = replay()
        publish(OUTPUT / REPORT_FILE, gzip.compress(_encoded(result), mtime=0))
        print(result['summary'])


if __name__ == '__main__':
    main()
