"""Recompute the locked Short17 5m setup on the opened JM2605 training window."""

import argparse
from collections import Counter, defaultdict, deque
from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import gzip
from hashlib import sha256
from inspect import getfile
import json
from pathlib import Path

from app.market_data.actual_dominant_research import ActualDominantResearchSegmentLoader
from app.market_data.research_inputs import _wire, payload_hash, safe_diagnostic
from scripts.research import subing_original_capital16_inputs as capture_source
from scripts.research import subing_original_short17 as short17
from scripts.research import subing_original_sizing as training_sources
from scripts.research import subing_original_training_chain as training
from scripts.research.subing_original_batch6 import publish


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'output/subing-original-evidence-19/probe'
ARCHIVE = OUT / 'market.json.gz'
REPORT = OUT / 'report.json'
MARKET_SHA256 = 'dd8f60511fe4e0ddafc3bcc166a3f1d93260eb61c40f906feca18c59224d3728'
POLICY_SHA256 = 'e15a06f8ddee90fcf5591bad2b21209026fbae6fb63a47c26a4a25212755f4a5'
SINCE, THROUGH = date(2025, 12, 5), date(2026, 2, 5)
CONTRACT, PRODUCT = 'JM2605', 'jm'
END = '2026-02-05 15:00'
SCOPE = 'JM2605_PREDECLARED_OPENED_TRAINING_2025_12_05_TO_2026_02_05'
FREQUENCIES = ('5m', '15m')
OHLCV = ('open', 'high', 'low', 'close', 'volume')
DT = datetime.fromisoformat


def _old_source(*, minutes=False):
    base, pins = training_sources.INPUT, training_sources.PINNED
    report = json.loads(short17.pinned(base / 'report.json', pins['report.json']))
    days = report['minute_days']
    if ((report['contract'], report['since'], report['through']) != (CONTRACT, str(SINCE), str(THROUGH))
            or len(days) != 43 or any(d['contract'] != CONTRACT or d['rank1'] is not True or d['status'] != 'VERIFIED' for d in days)
            or report['mode'] != 'OPENED_TRAINING_REPLAY_ONLY' or report['original_blind_scoring'] is not False):
        raise ValueError('PROBE19_OPENED_SCOPE_IDENTITY')
    if not minutes:
        return days
    raw = gzip.decompress(short17.pinned(base / 'account-tape.jsonl.gz', pins['account-tape.jsonl.gz']))
    # Only authenticated MinuteBatch rows enter this review.
    groups = []
    for line in raw.splitlines():
        record = json.loads(line)
        if record['kind'] == 'MinuteBatch':
            groups.extend(record['value']['rows'])
    return days, tuple(groups)


def _frozen_policy():
    lock = json.loads(short17.pinned(short17.LOCK, POLICY_SHA256))
    if (lock['policy'] != short17.rule.VERSION or short17.digest(Path(short17.rule.__file__)) != lock['model_sha256']
            or short17.digest(Path(short17.__file__)) != lock['replay_sha256']
            or short17.digest(Path(short17.lesson.__file__)) != lock['capture_sha256']
            or short17.rule.HIGHER.get('5m') != '15m' or '15m' in short17.rule.HIGHER):
        raise ValueError('PROBE19_FROZEN_POLICY_IDENTITY')
    return tuple((contract, DT(begin), DT(end)) for contract, begin, end in lock['held_out']['c3_full_archived_panel_contexts'])


def _range_days():
    return tuple(SINCE + timedelta(days=i) for i in range((THROUGH - SINCE).days + 1))


def _mds_metadata(market, witness):
    calendar = tuple(tuple(row) for row in market.calendar_day_facts(symbol=PRODUCT, since=SINCE, through=THROUGH))
    if (tuple(day for day, _ in calendar) != _range_days() or any(type(opened) is not bool for _, opened in calendar)
            or tuple(str(day) for day, opened in calendar if opened) != tuple(d['day'] for d in witness)):
        raise ValueError('PROBE19_CALENDAR_WINDOW_DOES_NOT_MATCH_TRAINING')
    segments = ActualDominantResearchSegmentLoader(market).owner_segments(symbol=PRODUCT, since=SINCE, through=THROUGH)
    confirmed = []
    for d in witness:
        day = date.fromisoformat(d['day'])
        owners = [seg.contract for seg in segments if seg.start_trading_day <= day <= seg.end_trading_day]
        if owners != [CONTRACT]:
            raise ValueError(f'PROBE19_RANK1_UNPROVEN {day.isoformat()}')
        windows = [dict(start=w.start, end=w.end) for w in market.session_windows(symbol=PRODUCT, trading_day=day)]
        identities = [(w['start'], w['end']) for w in windows]
        if not windows or identities != [(DT(w['start']), DT(w['end'])) for w in d['sessions']]:
            raise ValueError(f'PROBE19_SESSION_MISMATCH {day.isoformat()}')
        confirmed.append(dict(day=day, sessions=windows, rank1=owners[0], old_minute_source=d['source_sha256']))
    return dict(calendar=calendar, days=confirmed, rank1_sha256=payload_hash([asdict(item) for item in segments]))


def capture():
    """Use only the local read-only MDS adapter for this exact approved range."""
    from sqlalchemy import create_engine
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    _frozen_policy()
    witness = _old_source()
    config, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(config['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(config['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=150):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            series = [capture_source._series(market, PRODUCT, CONTRACT, frequency, END) for frequency in FREQUENCIES]
            metadata, gaps = None, []
            try:
                metadata = _mds_metadata(market, witness)
            except capture_source.DATA_ERRORS as exc:
                gaps.append(safe_diagnostic(exc, product=PRODUCT, stage='probe19_scope'))
            except ValueError as exc:
                if not str(exc).startswith('PROBE19_'):
                    raise
                gaps.append({'stage': 'probe19_scope', 'code': str(exc)})
    except SQLAlchemyError:
        raise ValueError('PROBE19_LOCAL_CATALOG_CONNECTION_FAILED') from None
    finally:
        engine.dispose()
    return _wire(dict(scope=SCOPE, window=(SINCE, THROUGH), contract=CONTRACT, series=series, metadata=metadata, gaps=gaps,
                      opened_readback_sha256=training_sources.PINNED, policy_lock_sha256=POLICY_SHA256))


def _validate(data):
    if ((data['scope'], data['window'], data['contract'], data['opened_readback_sha256'], data['policy_lock_sha256'])
            != (SCOPE, [str(SINCE), str(THROUGH)], CONTRACT, training_sources.PINNED, POLICY_SHA256)
            or tuple(s['frequency'] for s in data['series']) != FREQUENCIES):
        raise ValueError('PROBE19_INPUT_SCOPE')
    cutoff = DT(END).replace(tzinfo=capture_source.SHANGHAI)
    for series in data['series']:
        if (series['contract'], series['product'], series['trading_day'], DT(series['cutoff'])) != (CONTRACT, PRODUCT, str(THROUGH), cutoff):
            raise ValueError('PROBE19_SERIES_SCOPE')
        if series['status'] != 'VERIFIED':
            continue
        rows = series['rows']
        identity = [(DT(r['bar_end']), date.fromisoformat(r['trading_day'])) for r in rows]
        if (not identity or identity[-1] != (cutoff, THROUGH) or identity[0][1].isoformat() != series['listed']
                or any((end.utcoffset() is None or day > THROUGH) for end, day in identity)
                or any(a[0] >= b[0] or a[1] > b[1] for a, b in zip(identity, identity[1:]))
                or payload_hash(identity) != series['endpoints_sha256']
                or any(D(row['close']) <= 0 or D(row['volume']) < 0 for row in rows)):
            raise ValueError('PROBE19_SERIES_IDENTITY')
    return data


def load() -> dict:
    """Read the sealed MDS input without connecting to its Catalog or changing any files."""
    return _validate(json.loads(gzip.decompress(short17.pinned(ARCHIVE, MARKET_SHA256))))


def _aggregations(data, old_days, minute_rows):
    days = data['metadata']['days']
    if [p['day'] for p in days] != [p['day'] for p in old_days]:
        raise ValueError('PROBE19_TRAINING_DAYS_CHANGED')
    minute = defaultdict(dict)
    for row in minute_rows:
        b = row['execution']['bar']
        day, start, end = b['trading_day'], DT(b['session_open_at']), DT(b['bar_end'])
        bucket = minute[day, start]
        if b['physical_contract'] != CONTRACT or b['product'] != PRODUCT or row['active_rank1'] is not True or end in bucket:
            raise ValueError('PROBE19_ARCHIVE_MINUTE_IDENTITY')
        bucket[end] = b
    target = {s['frequency']: {DT(row['bar_end']): row for row in s['rows'] if row['trading_day'] >= str(SINCE)}
              for s in data['series']}
    counts = Counter()
    for now, old in zip(days, old_days, strict=True):
        sessions = [training.SessionWindow(DT(w['start']), DT(w['end'])) for w in now['sessions']]
        if (now['rank1'], now['old_minute_source']) != (CONTRACT, old['source_sha256']) or [(w.start, w.end) for w in sessions] != [
                (DT(w['start']), DT(w['end'])) for w in old['sessions']]:
            raise ValueError('PROBE19_TRAINING_SESSION_PROOF_CHANGED')
        for window in sessions:
            points = minute.pop((now['day'], window.start), {})
            if tuple(sorted(points)) != training.expected_intraday_ends((window,), '1m'):
                raise ValueError(f"PROBE19_MINUTE_ENDPOINTS {now['day']}")
            counts['1m'] += len(points)
            for freq, pool in target.items():
                left = window.start
                for end in training.expected_intraday_ends((window,), freq):
                    span = [points[left + timedelta(minutes=k)] for k in range(1, (end-left)//timedelta(minutes=1)+1)]
                    observed = pool.pop(end, None)
                    expected = (D(span[0]['open']), max(D(b['high']) for b in span), min(D(b['low']) for b in span),
                                D(span[-1]['close']), sum(D(b['volume']) for b in span))
                    if observed is None or observed['trading_day'] != now['day'] or tuple(D(observed[k]) for k in OHLCV) != expected:
                        raise ValueError(f'PROBE19_OHLCV_OR_ENDPOINT_MISMATCH {freq} {end.isoformat()}')
                    counts[freq] += 1
                    left = end
    if minute or any(target.values()):
        raise ValueError('PROBE19_UNUSED_MARKET_ENDPOINTS')
    return dict(counts)


def _frames(series, source, through=None):
    frequency = series['frequency']
    kernel = short17.SubingThs15mKernel(frequency=frequency)
    closes = deque(maxlen=21)
    state, previous = kernel.initial_state(), None
    for row in series['rows']:
        if through is not None and DT(row['bar_end']) > through:
            return
        closes.append(D(row['close']))
        state, point = kernel.step(state, float(closes[-1]), bar_end=row['bar_end'])
        average = sum(closes) / 21 if len(closes) == 21 else None
        previous = short17._bar(row, previous, CONTRACT, 'JM2605:opened-training', frequency, source,
                                average, (point.dif, point.dea))
        yield previous, previous.trading_day >= SINCE


def replay() -> dict:
    """Reproduce all eligible Short17 outcomes from the fixed archive, without writing or ordering."""
    charts = _frozen_policy()
    data = load()
    result = {'policy': short17.rule.VERSION, 'policy_lock_sha256': POLICY_SHA256, 'market_sha256': MARKET_SHA256,
              'scope': SCOPE, 'window': data['window'], 'historical_receipt_known': False, 'known_at': 'BAR_END_PROXY',
              'score': None, 'orders': [], 'scoring_change': False, 'independent_15m_entry_supported': False,
              'indicators': {'kernel_sha256': short17.digest(Path(getfile(short17.SubingThs15mKernel))),
                             'assessment_average': 'SMA21_ON_THE_SAME_PHYSICAL_CONTRACT'} }
    unavailable = data['gaps'] + [{k: v for k, v in s.items() if k != 'rows'} for s in data['series'] if s['status'] != 'VERIFIED']
    if unavailable or data['metadata'] is None:
        return dict(result, status='DATA_INSUFFICIENT', gaps=unavailable or [{'code':'PROBE19_METADATA_MISSING'}], events=[])
    days, minute = _old_source(minutes=True)
    try:
        aggregates = _aggregations(data, days, minute)
    except ValueError as exc:
        if not str(exc).startswith('PROBE19_'):
            raise
        return dict(result, status='DATA_INSUFFICIENT', gaps=[{'stage': 'TRAINING_1M_OHLCV_PROOF', 'code': str(exc)}], events=[])
    series_a, series_b = data['series']
    fast, slow = (tuple(_frames(s, MARKET_SHA256)) for s in data['series'])
    rows = tuple(short17._run(fast, slow, charts))
    if len(rows) != aggregates['5m'] or any(item[-2] for item in rows):
        raise ValueError('PROBE19_EVALUATION_COVERAGE_OR_HOLDOUT_CONFLICT')
    deaths = tuple(row for row in rows if row[-1].crossing == 'DEATH')
    checks = {rows[0][0].end: rows[0], rows[-1][0].end: rows[-1]}
    for row in deaths:
        if row[-1].reason not in {r[-1].reason for r in checks.values()} or row[-1].research == 'OPEN_SHORT':
            checks[row[0].end] = row
    for at, expected in checks.items():
        sliced_fast, sliced_slow = (tuple(_frames(s, MARKET_SHA256, through=at)) for s in (series_a, series_b))
        if tuple(short17._run(sliced_fast, sliced_slow, charts))[-1] != expected:
            raise ValueError('PROBE19_PREFIX_CROSS_CHANGED')
    return _wire(dict(result, status='VERIFIED_RESEARCH_ONLY', gaps=[], trading_days=len(days),
        aggregates=aggregates, full_prefix_counts={s['frequency']: len(s['rows']) for s in data['series']},
        listing={s['frequency']: s['listed'] for s in data['series']},
        mds_source_sha256={s['frequency']: s['source_sha256'] for s in data['series']},
        earliest_window_5m_endpoint=rows[0][0].end, latest_window_5m_endpoint=rows[-1][0].end,
        completed_rows=len(rows), actual_death_rows=len(deaths),
        strictly_before_15m_context_rows=sum(row[2] is not None and row[3] is not None
                                            and row[3].known < row[2].known < row[0].end for row in rows),
        strict_counts=dict(Counter(row[-1].strict for row in deaths)),
        research_counts=dict(Counter(row[-1].research for row in deaths)),
        reasons=dict(Counter(row[-1].reason for row in deaths)),
        whole_window_counts=dict(Counter(row[-1].research for row in rows)),
        verified_prefix_checks=len(checks), events=[short17._event(row) for row in deaths]))


def _save(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        publish(path, raw)
    if path.read_bytes() != raw:
        raise ValueError(f'PROBE19_ARCHIVE_ALREADY_DIFFERS {path.name}')
    print(sha256(raw).hexdigest(), path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--capture', action='store_true', help='capture the fixed local MDS scope via a read-only transaction')
    args = parser.parse_args()
    if args.capture:
        data = _validate(capture())
        raw = gzip.compress(capture_source.encode(data), mtime=0)
        print({s['frequency']: [s['status'], len(s.get('rows', ()))] for s in data['series']}, data['gaps'])
        if sha256(raw).hexdigest() != MARKET_SHA256:
            raise ValueError('PROBE19_CAPTURE_DIFFERS_FROM_SEAL')
        _save(ARCHIVE, raw)
    else:
        _save(REPORT, capture_source.encode(replay()))


if __name__ == '__main__':
    main()
