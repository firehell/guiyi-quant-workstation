"""Seal the cutoff-only market facts for the opened 2023 Original short cohorts."""

from __future__ import annotations

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, datetime, timedelta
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
from guiyi_quant.subing_original.entry import EntryObservation
from guiyi_quant.subing_original_feature_review_v2 import cross_chart_facts
from scripts.research.subing_original_batch6 import publish
from scripts.research.subing_original_feature_profiles import ROOT, read_events, read_training
from scripts.research.subing_phase2_signal_study import TRAIN, candidate_identity, load_tape
from scripts.research.subing_phase2_signals import HIGHER


VERSION = 'subing_original_short_inputs_v1'
TRAINING = ROOT / 'output/subing-phase2-s03-fold01-training'
TRAINING_SHA256 = '41d19c6b395b5a4bab084e9d1b5516d81c3f9c09291104e2896f2d5ba84f1178'
OUTPUT = ROOT / 'output/subing-original-short-09/inputs'
DATA_NAME = 'market.json.gz'
SEAL_NAME = 'seal.json'
COHORTS = {'jm:30m:SHORT': 108, 'jm:60m:SHORT': 58, 'sa:30m:SHORT': 99}
LOCAL_BARS, HIGHER_BARS = 28, 3
INDICATORS = ('ema21', 'dif', 'dea', 'histogram')
BAR_FIELDS = (
    'product', 'contract', 'segment_id', 'frequency', 'trading_day', 'bar_end', 'confirmed_at', 'owned',
    'open', 'high', 'low', 'close', 'volume', *INDICATORS,
)


def _id(frame):
    return f'{frame.segment_id}:{frame.frequency}:{frame.bar_end.isoformat()}'


def _bar(frame):
    return _wire({**{key: getattr(frame, key) for key in BAR_FIELDS}, 'source_identity': _id(frame)})


def _as_datetime(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError('SHORT_INPUT_CLOCK')
    return at


def _decimal(value):
    return Decimal(str(value)) if value is not None else None


def rebuild_cross(event):
    """Recompute the physical dead cross from the two sealed completed bars."""
    previous, current = event['context'][-2:]
    at = _as_datetime(event['observed_at'])
    observed = EntryObservation(
        event['product'], event['contract'], event['frequency'], date.fromisoformat(event['trading_day']),
        _as_datetime(current['bar_end']), _as_datetime(current['confirmed_at']), current['source_identity'],
        cross='DEATH', dif=_decimal(current['dif']), dea=_decimal(current['dea']),
        previous_dif=_decimal(previous['dif']), previous_dea=_decimal(previous['dea']),
        close=_decimal(current['close']), ema21=_decimal(current['ema21']), volume=_decimal(current['volume']),
        previous_volume=_decimal(previous['volume']), previous_bar_end=_as_datetime(previous['bar_end']),
        previous_confirmed_at=_as_datetime(previous['confirmed_at']), previous_source_identity=previous['source_identity'],
    )
    cross = cross_chart_facts(observed, as_of=at)
    if cross is None or cross.scope.side != 'SHORT':
        raise ValueError('SHORT_INPUT_CROSS_UNPROVEN')
    return _wire(asdict(cross))


def _eligibility(rows, expected):
    missing = {k: sum(row[k] is None for row in rows) for k in INDICATORS}
    return {
        'status': 'PARTIAL_HISTORY' if len(rows) < expected else (
            'INDICATOR_WARMUP' if any(missing.values()) else 'VERIFIED'
        ),
        'required_bars': expected, 'actual_bars': len(rows), 'missing_indicators': missing,
    }


def _qualification(event):
    local = _eligibility(event['context'], LOCAL_BARS)
    higher = {freq: _eligibility(rows, HIGHER_BARS) for freq, rows in sorted(event['higher'].items())}
    daily = event['higher']['1d']
    prior = event['prior_trading_day']
    day_matches = prior is not None and bool(daily) and daily[-1]['trading_day'] == prior
    gaps = []
    for key, item in [('local', local), *higher.items()]:
        if item['required_bars'] != item['actual_bars']:
            gaps.append(f'{key}:PARTIAL_HISTORY')
        if any(item['missing_indicators'].values()):
            gaps.append(f'{key}:INDICATOR_WARMUP')
    if prior is None:
        gaps.append('1d:PRIOR_TRADING_DAY_UNPROVEN')
    elif not day_matches:
        gaps.append('1d:PREVIOUS_TRADING_DAY_BAR_UNPROVEN')
    return {
        'cross_rebuilt': True, 'local': local, 'higher': higher,
        'daily_on_prior_trading_day': day_matches, 'gaps': gaps,
    }


def _prior_open_days(calendar):
    """Use authoritative opening days only where the intervening calendar is complete."""
    result = {}
    previous_date = previous_open = None
    for day, is_open in calendar:
        if previous_date is not None and day <= previous_date:
            raise ValueError('SHORT_INPUT_CALENDAR_ORDER')
        if previous_date is not None and day != previous_date + timedelta(days=1):
            previous_open = None
        if is_open:
            result[day] = previous_open
            previous_open = day
        previous_date = day
    return result


def _blocks(frames):
    blocks = defaultdict(list)
    for frame in frames:
        blocks[frame.segment_id, frame.frequency].append(frame)
    clocks = {k: [f.confirmed_at for f in rows] for k, rows in blocks.items()}
    if any(any(a >= b for a, b in zip(clock, clock[1:])) for clock in clocks.values()):
        raise ValueError('SHORT_INPUT_FRAME_ORDER')
    return blocks, clocks


def _cohort(event):
    return ':'.join(event[key] for key in ('product', 'frequency', 'side'))


def capture_event(original, blocks, clocks, prior):
    anchor = _as_datetime(original['observed_at'])
    segment, frequency = original['segment_id'], original['frequency']
    key = segment, frequency
    stop = bisect_right(clocks[key], anchor)
    local = blocks[key][max(0, stop - LOCAL_BARS):stop]
    if (len(local) < 2 or _id(local[-1]) != original['event_id']
            or _wire(asdict(local[-1])) != original['factor_frame']):
        raise ValueError('SHORT_INPUT_MDS_EVENT_DRIFT')
    current = local[-1]
    prior_day = prior.get(current.trading_day)
    archived_higher = {row['frequency']: row for row in original['higher_context']}
    upper = {}
    for freq in HIGHER[frequency]:
        key = segment, freq
        stop = bisect_left(clocks.get(key, ()), anchor)
        available = blocks.get(key, ())
        if stop and _wire(asdict(available[stop - 1])) != archived_higher.get(freq):
            raise ValueError('SHORT_INPUT_MDS_HIGHER_DRIFT')
        if not stop and freq in archived_higher:
            raise ValueError('SHORT_INPUT_MDS_HIGHER_DRIFT')
        # The recorded clock uses completed endpoints. Explicitly exclude a
        # same or later endpoint, and keep only daily rows from previous days.
        while stop and (
            available[stop - 1].bar_end >= current.bar_end
            or freq == '1d' and (prior_day is None or available[stop - 1].trading_day > prior_day)
        ):
            stop -= 1
        upper[freq] = [_bar(frame) for frame in available[max(0, stop - HIGHER_BARS):stop]]
    event = {
        **{k: original[k] for k in ('event_id', 'product', 'contract', 'frequency', 'side', 'segment_id',
                                   'trading_day', 'observed_at')},
        'prior_trading_day': prior_day.isoformat() if prior_day is not None else None,
        'context': [_bar(frame) for frame in local], 'higher': upper,
    }
    facts = rebuild_cross(event)
    if (_decimal(facts['height_points']) != _decimal(original['factor_frame']['crossing_height'])
            or _decimal(facts['volume_ratio']) != _decimal(original['factor_frame']['volume_ratio'])
            or current.previous_low != local[-2].low or current.previous_high != local[-2].high):
        raise ValueError('SHORT_INPUT_CROSS_REBUILD_MISMATCH')
    event['facts'] = facts
    event['qualification'] = _qualification(event)
    return event


def _validate_rows(event, rows, frequency, *, upper):
    anchor = _as_datetime(event['observed_at'])
    signal_end = _as_datetime(event['context'][-1]['bar_end'])
    last_end = last_known = None
    for row in rows:
        end, known = _as_datetime(row['bar_end']), _as_datetime(row['confirmed_at'])
        if (
            any(row[key] != event[key] for key in ('product', 'contract', 'segment_id'))
            or row['frequency'] != frequency or row['source_identity'] != f'{event["segment_id"]}:{frequency}:{row["bar_end"]}'
            or end > known or known > anchor or row['trading_day'] > event['trading_day']
            or last_end is not None and (end <= last_end or known <= last_known)
            or upper and (end >= signal_end or known >= anchor)
            or frequency == '1d' and (
                event['prior_trading_day'] is None or row['trading_day'] > event['prior_trading_day']
            )
        ):
            raise ValueError('SHORT_INPUT_ROW_SCOPE_OR_CLOCK')
        last_end, last_known = end, known


def _validate(data):
    if data['version'] != VERSION or data['training_sha256'] != TRAINING_SHA256 or tuple(data['window']) != tuple(map(str, TRAIN)):
        raise ValueError('SHORT_INPUT_SCOPE')
    if data['cohorts'] != COHORTS or Counter(_cohort(e) for e in data['events'].values()) != COHORTS:
        raise ValueError('SHORT_INPUT_COHORT_COUNTS')
    for proof in data['calendar_evidence'].values():
        if payload_hash(proof['days']) != proof['calendar_sha256']:
            raise ValueError('SHORT_INPUT_CALENDAR_HASH')
        prior_days = _prior_open_days((date.fromisoformat(day), open_) for day, open_ in proof['days'])
        expected = {day: _wire(prior_days[date.fromisoformat(day)]) for day in proof['prior_by_event_day']}
        if expected != proof['prior_by_event_day']:
            raise ValueError('SHORT_INPUT_PRIOR_TRADING_DAY_DRIFT')
    gaps = {}
    for eid, event in data['events'].items():
        frequency = event['frequency']
        local, higher = event['context'], event['higher']
        prior = event['prior_trading_day']
        if (
            event['event_id'] != eid or not 2 <= len(local) <= LOCAL_BARS or local[-1]['source_identity'] != eid
            or local[-1]['confirmed_at'] != event['observed_at'] or local[-1]['trading_day'] != event['trading_day']
            or not local[-1]['owned'] or set(higher) != set(HIGHER[frequency])
            or any(len(rows) > HIGHER_BARS for rows in higher.values())
            or not data['window'][0] <= event['trading_day'] <= data['window'][1]
            or prior is not None and prior >= event['trading_day']
            or data['calendar_evidence'][event['product']]['prior_by_event_day'][event['trading_day']] != prior
        ):
            raise ValueError('SHORT_INPUT_EVENT_SCOPE_OR_CLOCK')
        _validate_rows(event, local, frequency, upper=False)
        for freq, rows in higher.items():
            _validate_rows(event, rows, freq, upper=True)
        if rebuild_cross(event) != event['facts'] or _qualification(event) != event['qualification']:
            raise ValueError('SHORT_INPUT_REBUILT_FACT_DRIFT')
        if event['qualification']['gaps']:
            gaps[eid] = event['qualification']['gaps']
    if gaps != data['shortfalls']:
        raise ValueError('SHORT_INPUT_SHORTFALLS_DRIFT')


def capture(market, training, source=TRAINING):
    if training['training_hash'] != TRAINING_SHA256 or candidate_identity() != training['candidate_code']:
        raise ValueError('SHORT_INPUT_FIRST_FOLD_IDENTITY')
    events, evidence, calendars = {}, {}, {}
    for product in ('jm', 'sa'):
        originals = [row for row in read_events(
            source, product, training['event_hashes'][product], training['training_source'][product],
        ) if _cohort(row) in COHORTS]
        tape = load_tape(market, product)
        source_hash = payload_hash(tape.evidence)
        if tape.window != TRAIN or source_hash != payload_hash(training['training_source'][product]):
            raise ValueError('SHORT_INPUT_FIRST_FOLD_SOURCE_DRIFT')
        eligible = {freq for group in COHORTS for p, freq, _ in [group.split(':')] if p == product}
        current_ids = {_id(frame) for frame in tape.frames if frame.owned and frame.cross == 'DEATH' and frame.frequency in eligible}
        if current_ids != {e['event_id'] for e in originals}:
            raise ValueError('SHORT_INPUT_MDS_COHORT_DRIFT')
        blocks, clocks = _blocks(tape.frames)
        start = min(f.trading_day for f in tape.frames)
        end = max(date.fromisoformat(event['trading_day']) for event in originals)
        calendar = tuple((day, open_) for day, open_ in market.catalog.calendar_days(product, start, end))
        prior = _prior_open_days(calendar)
        selected_days = {date.fromisoformat(event['trading_day']) for event in originals}
        if not selected_days <= prior.keys():
            raise ValueError('SHORT_INPUT_EVENT_CALENDAR_UNPROVEN')
        for row in originals:
            events[row['event_id']] = capture_event(row, blocks, clocks, prior)
        calendars[product] = _wire({
            'source': 'MDS_CATALOG_TRADING_CALENDAR', 'since': start, 'through': end,
            'days': calendar, 'calendar_sha256': payload_hash(calendar),
            'prior_by_event_day': {day.isoformat(): prior[day] for day in sorted(selected_days)},
        })
        evidence[product] = _wire({
            'source_sha256': source_hash, 'archive_event_sha256': training['event_hashes'][product],
            'block_evidence': tape.evidence,
        })
        market.release_decoded_read_caches()
    data = _wire({
        'version': VERSION, 'window': TRAIN, 'training_sha256': TRAINING_SHA256,
        'market_clock': 'HISTORICAL_COMPLETED_ENDPOINT_PROXY', 'cohorts': COHORTS,
        'events': events, 'source_evidence': evidence, 'calendar_evidence': calendars,
        'shortfalls': {key: row['qualification']['gaps'] for key, row in events.items() if row['qualification']['gaps']},
    })
    _validate(data)
    return data


def _encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def load(directory=OUTPUT, *, expected_sha256=None):
    """Read back the frozen cutoff-only market input and recheck all event boundaries."""
    directory = Path(directory)
    lock = json.loads((directory / SEAL_NAME).read_bytes())
    raw = (directory / DATA_NAME).read_bytes()
    actual = sha256(raw).hexdigest()
    if lock['version'] != VERSION or lock['archive_sha256'] != actual or expected_sha256 not in (None, actual):
        raise ValueError('SHORT_INPUT_SEAL_MISMATCH')
    data = json.loads(gzip.decompress(raw))
    if lock['payload_sha256'] != payload_hash(data):
        raise ValueError('SHORT_INPUT_PAYLOAD_MISMATCH')
    _validate(data)
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--readback', action='store_true')
    args = parser.parse_args()
    if args.readback:
        data = load()
        print(COHORTS, len(data['shortfalls']))
        return
    if (OUTPUT / DATA_NAME).exists() or (OUTPUT / SEAL_NAME).exists():
        parser.error('The input seal already exists')
    training, _ = read_training(TRAINING)
    settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=240):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            data = capture(market, training)
            data['catalog_schema'] = db.scalar(text('SELECT version_num FROM alembic_version'))
    finally:
        engine.dispose()
    data['generator_sha256'] = sha256(Path(__file__).read_bytes()).hexdigest()
    raw = gzip.compress(_encoded(data), mtime=0)
    digest = sha256(raw).hexdigest()
    lock = {'version': VERSION, 'archive_sha256': digest, 'payload_sha256': payload_hash(data)}
    OUTPUT.mkdir(parents=True, exist_ok=True)
    publish(OUTPUT / DATA_NAME, raw)
    publish(OUTPUT / SEAL_NAME, _encoded(lock) + b'\n')
    if load(expected_sha256=digest) != data:
        raise ValueError('SHORT_INPUT_READBACK_MISMATCH')
    print(digest, COHORTS, len(data['shortfalls']))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        detail = str(exc) if isinstance(exc, ValueError) and str(exc).startswith('SHORT_INPUT_') else ''
        print(f'SHORT_INPUT_CAPTURE_FAILED {type(exc).__name__} {detail}')
        raise SystemExit(2) from None
