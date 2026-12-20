"""Read-only shared Original market input for the two registered February 2026 days."""

from __future__ import annotations

import argparse
from collections import defaultdict
from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal
import gzip
from hashlib import sha256
import json
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.market_data.actual_dominant_research import ActualDominantResearchSegmentLoader
from app.market_data.catalog import MarketCatalog
from app.market_data.coverage_source import DatabaseCoverageSource
from app.market_data.domain import BarFrequency, ContractTradingDayQuery
from app.market_data.market_data_service import MarketDataService
from app.market_data.research_inputs import ResearchInputError, _wire, payload_hash, validate_series
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import load_private_readonly_settings
from guiyi_quant.trading_universe import TRADING_PRODUCTS
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_training_chain as training
from scripts.research.subing_original_account_witness import DAYS, archive_days
from scripts.research.subing_original_batch6 import publish
from scripts.research.subing_original_portfolio_signals import JM_TRAINING, JM_TRAINING_SHA
from scripts.research.subing_original_roll_check import ARCHIVE, PINNED, WITNESS
from scripts.research.subing_phase2_coverage import DATA_ERRORS, ROOT, diagnostic


VERSION = 'subing_original_shared_market_inputs_v1'
PROTOCOL = ROOT / 'docs/research/subing-original-shared-protocol.md'
PROTOCOL_SHA = '5d14cf1b7978cb9ed7f2bd12fc56b59f04717e57d47c14086fa8f236dff51a3a'
OUTPUT = ROOT / 'output/subing-original-shared-12/inputs'
INPUT_NAME = 'market.json.gz'
SEAL_NAME = 'seal.json'
MARKET_SHA = '6d5f63710babaf1991eff993ccc95c6b02ef2daddc0724fac2f344769c515873'
FREQUENCIES = ('15m', '30m', '60m', '1d')
OHLCV = ('open', 'high', 'low', 'close', 'volume')
DT = datetime.fromisoformat
D = Decimal
WITNESS_RUN = 'original-execution-witness-shared-1000000-1-1'


def _checked(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f'SHARED_INPUT_SOURCE_DRIFT {path.name}')
    return raw


def _encoded(data):
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()


def read_witness():
    witness_sha = PINNED[WITNESS]
    witness = json.loads(_checked(WITNESS, witness_sha))
    if tuple(witness['trading_days']) != tuple(map(str, DAYS)):
        raise ValueError('SHARED_INPUT_WITNESS_WINDOW')
    rank = {(e['product'], e['day']): e for e in witness['rank1_evidence']}
    if len(rank) != len(witness['rank1_evidence']) or set(rank) != {
        (p, str(day)) for p in TRADING_PRODUCTS for day in DAYS
    }:
        raise ValueError('SHARED_INPUT_WITNESS_PRODUCT_DAYS')
    run, = (r for r in witness['all_15_explicit_requests'] if r['run_id'] == WITNESS_RUN)
    minutes, files = [], {}
    for part in ('prefix', 'suffix'):
        descriptor = run['journal'][part]
        name = descriptor['filename']
        if Path(name).name != name:
            raise ValueError('SHARED_INPUT_WITNESS_PATH')
        payload = gzip.decompress(_checked(WITNESS.parent / name, descriptor['file_sha256']))
        if sha256(payload).hexdigest() != descriptor['stream_sha256'] or len(payload.splitlines()) != descriptor['count']:
            raise ValueError('SHARED_INPUT_WITNESS_STREAM')
        files[name] = descriptor['file_sha256']
        for line in payload.splitlines():
            command = json.loads(line)['command']
            if command['kind'] == 'MinuteBatch':
                minutes.append(command)
    identity = {'witness_sha256': witness_sha, 'run_id': WITNESS_RUN, 'minute_shards': files,
                'execution_source_sha256': witness['archived_fact_hashes']}
    return minutes, rank, identity


def _group_minutes(commands):
    grouped = defaultdict(list)
    last = None
    if len(commands) != 1110:
        raise ValueError('SHARED_INPUT_MINUTE_BATCH_COUNT')
    for cmd in commands:
        if set(cmd) != {'kind', 'value'} or cmd['kind'] != 'MinuteBatch' or set(cmd['value']) != {'rows'}:
            raise ValueError('SHARED_INPUT_UNEXPECTED_ACCOUNT_COMMAND')
        items = journal._command(cmd).rows
        if not items:
            raise ValueError('SHARED_INPUT_EMPTY_MINUTE')
        stamp = items[0].received_at
        day = items[0].execution.bar.trading_day
        if (
            last is not None and stamp <= last or day not in DAYS
            or len({r.execution.bar.product for r in items}) != len(items)
        ):
            raise ValueError('SHARED_INPUT_SAME_CLOCK_IDENTITY')
        for row in items:
            b = row.execution.bar
            if (
                b.bar_end != stamp or b.confirmed_at != stamp or row.received_at != stamp or b.trading_day != day
                or b.product not in TRADING_PRODUCTS or not row.active_rank1
            ):
                raise ValueError('SHARED_INPUT_MINUTE_IDENTITY')
            grouped[b.product, day].append(row)
        last = stamp
    if sum(map(len, grouped.values())) != 9810 or set(grouped) != {(p, d) for p in TRADING_PRODUCTS for d in DAYS}:
        raise ValueError('SHARED_INPUT_MINUTE_COVERAGE')
    return grouped


def _bind_day(minutes, proof, windows, terms):
    expected = training.expected_intraday_ends(windows, '1m')
    if (
        not windows or proof['rank1'] is not True or proof['status'] != 'VERIFIED'
        or len(minutes) != proof['count'] or tuple(row.received_at for row in minutes) != expected
    ):
        raise ValueError('SHARED_INPUT_DAY_ENDPOINTS')
    facts, lower, upper = terms
    if [lower, upper] != proof['order_bounds']:
        raise ValueError('SHARED_INPUT_BOUNDS_ARCHIVE_DRIFT')
    for row in minutes:
        b = row.execution.bar
        session = next(window for window in windows if window.start < b.bar_end <= window.end)
        if (
            (b.product, b.physical_contract, str(b.trading_day)) != (proof['product'], proof['contract'], proof['day'])
            or b.session_open_at != session.start or b.session_close_at != windows[-1].end
            or row.facts_known_at != windows[0].start or row.execution.facts != facts
            or (row.minimum_order, row.maximum_order) != (lower, upper)
            or b.source_identity != f'{proof["source_sha256"]}:{b.bar_end.isoformat()}'
        ):
            raise ValueError('SHARED_INPUT_MINUTE_TERMS_OR_SESSION_DRIFT')


def _previous_day(market, product, day):
    previous = market.previous_trading_day(product, day)
    calendar = tuple((when, opened) for when, opened in market.calendar_day_facts(
        symbol=product, since=previous, through=day,
    ))
    expected = tuple(previous + timedelta(days=i) for i in range((day - previous).days + 1))
    if (
        tuple(when for when, _ in calendar) != expected
        or [when for when, opened in calendar if opened] != [previous, day]
    ):
        raise ValueError('SHARED_INPUT_PREVIOUS_TRADING_DAY')
    return previous, {'source': 'MDS_CALENDAR', 'calendar': calendar, 'sha256': payload_hash(calendar)}


def _metadata(market, product, frozen_rank, grouped, owners, terms, jm_days):
    if tuple(tuple(r) for r in market.calendar_day_facts(symbol=product, since=DAYS[0], through=DAYS[-1])) != tuple(
        (day, True) for day in DAYS
    ):
        raise ValueError('SHARED_INPUT_TRADING_DAYS')
    segments = ActualDominantResearchSegmentLoader(market).owner_segments(symbol=product, since=DAYS[0], through=DAYS[-1])
    mapping = {}
    day_rows = []
    for day in DAYS:
        proof = frozen_rank[product, str(day)]
        contract, = (s.contract for s in segments if s.start_trading_day <= day <= s.end_trading_day)
        if contract != proof['contract'] or owners.get((product, day)) != contract:
            raise ValueError('SHARED_INPUT_RANK1_ARCHIVE_MISMATCH')
        windows = market.session_windows(symbol=product, trading_day=day)
        _bind_day(grouped[product, day], proof, windows, terms[contract, day])
        prior, prior_proof = _previous_day(market, product, day)
        if product == 'jm':
            original = jm_days[str(prior)]
            if original['status'] != 'VERIFIED' or original['contract'] != 'JM2605' or not original['rank1']:
                raise ValueError('SHARED_INPUT_JM_TRAINING_PRIOR_DAY')
            prior_proof['jm_training_prior_day'] = original
            prior_proof['jm_training_report_sha256'] = JM_TRAINING_SHA
        mapping[day] = contract
        lower, upper = proof['order_bounds']
        day_rows.append(_wire({
            **proof, 'sessions': [asdict(window) for window in windows],
            'rank1_mapping_sha256': payload_hash([asdict(row) for row in segments]),
            'prior_trading_day': prior, 'prior_day_proof': prior_proof,
            'execution_status': 'ARCHIVED_TERMS_WITH_BOUNDS' if lower is not None and upper is not None
                                else 'ORDER_BOUNDS_UNPROVEN',
            'execution_known_at': 'RESEARCH_SESSION_OPEN_PROXY',
        }))
    if len(set(mapping.values())) != 1:
        raise ValueError('SHARED_INPUT_UNREGISTERED_OWNER_SWITCH')
    return next(iter(mapping.values())), day_rows


def _canonical_rows(market, product, contract, frequency, listing, cutoff):
    freq = BarFrequency(frequency)
    expected = market.expected_contract_replay_endpoints(
        symbol=product, contract=contract, frequency=freq, trading_day=DAYS[-1], cutoff=cutoff, since=listing,
    )
    answer = market.query_contract_trading_days(
        ContractTradingDayQuery(product, contract, freq, listing, DAYS[-1]),
    )
    if answer.requested_trading_day_window != (listing, DAYS[-1]):
        raise ResearchInputError('SHARED_INPUT_LISTING_WINDOW_DRIFT')
    validate_series(answer, product=product, contract=contract, frequency=freq, expected=expected)
    output = [_wire({'contract': contract, 'bar_end': bar.bar_end, 'trading_day': bar.trading_day,
                     **{key: getattr(bar, key) for key in OHLCV}}) for bar in answer.bars]
    return output, {'bars_sha256': payload_hash([b.as_record() for b in answer.bars]),
                    'expected_endpoints_sha256': payload_hash(expected)}


def _check_target_bars(product, frequency, day_rows, target, grouped):
    session_sets = {
        date.fromisoformat(d['day']): tuple(training.SessionWindow(DT(w['start']), DT(w['end'])) for w in d['sessions'])
        for d in day_rows
    }
    by_clock = {DT(row['bar_end']): row for row in target}
    if frequency == '1d':
        expected = tuple(windows[-1].end for windows in session_sets.values())
        if len(by_clock) != len(target) or tuple(by_clock) != expected or any(
            by_clock[windows[-1].end]['trading_day'] != day.isoformat() for day, windows in session_sets.items()
        ):
            raise ResearchInputError('SHARED_INPUT_DAILY_COMPLETED_ENDPOINT')
        return 'NATIVE_D1_SESSION_ENDPOINT'
    expected = set()
    for day, windows in session_sets.items():
        candles = {r.received_at: r.execution.bar for r in grouped[product, day]}
        for window in windows:
            start = window.start
            for end in training.expected_intraday_ends((window,), frequency):
                expected.add(end)
                row = by_clock.get(end)
                if row is None or row['trading_day'] != day.isoformat():
                    raise ResearchInputError('SHARED_INPUT_INTRADAY_ENDPOINT')
                span = training.expected_intraday_ends((training.SessionWindow(start, end),), '1m')
                bars = [candles[at] for at in span]
                ohlcv = bars[0].open, max(b.high for b in bars), min(b.low for b in bars), bars[-1].close, sum(b.volume for b in bars)
                if ohlcv != tuple(D(row[k]) for k in OHLCV):
                    raise ResearchInputError('SHARED_INPUT_MINUTE_AGGREGATION_DRIFT')
                start = end
    if len(target) != len(by_clock) or set(by_clock) != expected:
        raise ResearchInputError('SHARED_INPUT_INTRADAY_EXACT_COVERAGE')
    return 'ORIGINAL_WITNESS_1M_EXACT_OHLCV'


def _jm_equivalent(current, archived):
    return len(current) == len(archived) and all(
        DT(a['bar_end']) == DT(b['bar_end']) and a['trading_day'] == b['trading_day']
        and tuple(D(a[k]) for k in OHLCV) == tuple(D(b[k]) for k in OHLCV)
        for a, b in zip(current, archived, strict=True)
    )


def capture(market, schema):
    commands, rank, source = read_witness()
    grouped = _group_minutes(commands)
    owners, terms, fact_hashes = archive_days(ARCHIVE, TRADING_PRODUCTS, DAYS)
    if fact_hashes != source['execution_source_sha256']:
        raise ValueError('SHARED_INPUT_WITNESS_EXECUTION_ARCHIVE_DRIFT')
    report = json.loads(_checked(JM_TRAINING, JM_TRAINING_SHA))
    prior_jm = {d['day']: d for d in report['minute_days']}
    jm_rows, jm_hashes = training.structures.read_archive()
    rows, days, gaps, evidence = {}, {}, {}, {}
    for product in TRADING_PRODUCTS:
        contract, day_rows = _metadata(market, product, rank, grouped, owners, terms, prior_jm)
        listing = market.catalog.contract_fact(product, contract).listed_date
        cutoff = DT(day_rows[-1]['sessions'][-1]['end'])
        rows[product], days[product], evidence[product] = {}, day_rows, {}
        for freq in FREQUENCIES:
            try:
                decoded, proof = _canonical_rows(market, product, contract, freq, listing, cutoff)
                current = [row for row in decoded if row['trading_day'] >= str(DAYS[0])]
                method = _check_target_bars(product, freq, day_rows, current, grouped)
                warm = len(decoded) - len(current)
                if warm < 35:
                    raise ResearchInputError('SHARED_INPUT_WARMUP_TOO_SHORT', diagnostic={'actual_count': warm})
                if product == 'jm':
                    archived = jm_rows[freq]
                    if not _jm_equivalent(decoded, archived):
                        raise ResearchInputError('SHARED_INPUT_JM_ARCHIVE_DRIFT')
                    decoded = [{**{k: row[k] for k in ('bar_end', 'trading_day', *OHLCV)}, 'contract': contract}
                               for row in archived]
                    proof['existing_jm_series_sha256'] = jm_hashes[f'{freq}.json']
            except DATA_ERRORS as exc:
                shortage = {'status': 'DATA_INSUFFICIENT', 'reason': exc.code, 'diagnostic': diagnostic(exc)}
                gaps.setdefault(product, {})[freq] = shortage
                evidence[product][freq] = shortage
            else:
                rows[product][freq] = decoded
                evidence[product][freq] = {
                    'status': 'VERIFIED', 'listing': listing, 'through': DAYS[-1], 'cutoff': cutoff,
                    'warmup_bars': warm, 'window_bars': len(current), 'bars_source_check': method,
                    'input_rows_sha256': payload_hash(decoded), **proof,
                }
        market.release_decoded_read_caches()
        print(product, tuple(rows[product]), tuple(gaps.get(product, {})), flush=True)
    return _wire({
        'version': VERSION, 'protocol_sha256': PROTOCOL_SHA, 'catalog_schema': schema, 'window': DAYS,
        'minutes': commands, 'rows': rows, 'days': days, 'gaps': gaps, 'market_evidence': evidence, 'source_evidence': source,
        'terms_clock': 'RESEARCH_SESSION_OPEN_PROXY_NO_HISTORICAL_RECEIPT_CLOCK',
    })


def _capture():
    _checked(PROTOCOL, PROTOCOL_SHA)
    settings, _ = load_private_readonly_settings(Path.home() / 'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = create_engine(normalize_database_url(settings['DATABASE_URL']), connect_args={'connect_timeout': 5})
    try:
        with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=300):
            market = MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root))
            market.replay_coverage = DatabaseCoverageSource(db, ROOT / 'data/universe/product_window_starts.csv',
                                                           reuse_session_windows=True)
            return capture(market, db.scalar(text('SELECT version_num FROM alembic_version')))
    except OperationalError:
        raise ValueError('SHARED_INPUT_CATALOG_UNREACHABLE') from None
    finally:
        engine.dispose()


def seal(data, directory=OUTPUT):
    raw = gzip.compress(_encoded(data), mtime=0)
    lock = {'version': VERSION, 'archive_sha256': sha256(raw).hexdigest(), 'payload_sha256': payload_hash(data)}
    if lock['archive_sha256'] != MARKET_SHA:
        raise ValueError('SHARED_INPUT_FROZEN_ARCHIVE_DRIFT')
    directory.mkdir(parents=True, exist_ok=True)
    publish(directory / INPUT_NAME, raw)
    publish(directory / SEAL_NAME, _encoded(lock) + b'\n')
    return lock


def load(directory=OUTPUT, *, expected_sha256=None):
    directory = Path(directory)
    lock = json.loads((directory / SEAL_NAME).read_bytes())
    if expected_sha256 not in (None, MARKET_SHA) or lock['archive_sha256'] != MARKET_SHA:
        raise ValueError('SHARED_INPUT_MARKET_IDENTITY')
    raw = _checked(directory / INPUT_NAME, MARKET_SHA)
    data = json.loads(gzip.decompress(raw))
    if (lock['version'] != VERSION or data['version'] != VERSION or data['protocol_sha256'] != PROTOCOL_SHA
            or tuple(data['window']) != tuple(map(str, DAYS)) or lock['payload_sha256'] != payload_hash(data)):
        raise ValueError('SHARED_INPUT_SEALED_SCOPE')
    validate_sealed(data)
    return data


def validate_sealed(data):
    grouped = _group_minutes(data['minutes'])
    if any(set(data[key]) != set(TRADING_PRODUCTS) for key in ('days', 'rows', 'market_evidence')):
        raise ValueError('SHARED_INPUT_SEALED_PRODUCT_SCOPE')
    for product, proofs in data['days'].items():
        if [d['day'] for d in proofs] != list(map(str, DAYS)):
            raise ValueError('SHARED_INPUT_SEALED_DAY_SCOPE')
        for proof in proofs:
            day = date.fromisoformat(proof['day'])
            windows = tuple(training.SessionWindow(DT(w['start']), DT(w['end'])) for w in proof['sessions'])
            minute = grouped[product, day][0]
            _bind_day(grouped[product, day], proof, windows, (
                minute.execution.facts, minute.minimum_order, minute.maximum_order,
            ))
            prior = proof['prior_day_proof']
            if (payload_hash(prior['calendar']) != prior['sha256']
                    or [d for d, opened in prior['calendar'] if opened] != [proof['prior_trading_day'], proof['day']]):
                raise ValueError('SHARED_INPUT_SEALED_PRIOR_DAY')
        rows = data['rows'][product]
        gaps = data['gaps'].get(product, {})
        if set(rows) & set(gaps) or set(rows) | set(gaps) != set(FREQUENCIES):
            raise ValueError('SHARED_INPUT_SEALED_FREQUENCY_SCOPE')
        for freq, series in rows.items():
            evidence = data['market_evidence'][product][freq]
            target = [row for row in series if row['trading_day'] >= str(DAYS[0])]
            if (payload_hash(series) != evidence['input_rows_sha256']
                    or len(series) != evidence['warmup_bars'] + evidence['window_bars']
                    or any(row['contract'] != proofs[0]['contract'] for row in series)):
                raise ValueError('SHARED_INPUT_SEALED_SERIES_IDENTITY')
            _check_target_bars(product, freq, proofs, target, grouped)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--readback', action='store_true')
    args = parser.parse_args()
    if args.readback:
        data = load()
        print(len(data['minutes']), {p: list(f) for p, f in data['gaps'].items()})
        return
    if (OUTPUT / INPUT_NAME).exists() or (OUTPUT / SEAL_NAME).exists():
        parser.error('Use an empty output directory')
    data = _capture()
    lock = seal(data)
    if data != load(expected_sha256=lock['archive_sha256']):
        raise ValueError('SHARED_INPUT_READBACK_DRIFT')
    print(lock)


if __name__ == '__main__':
    main()
