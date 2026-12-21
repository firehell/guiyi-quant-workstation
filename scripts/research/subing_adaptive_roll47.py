"""Read-only old-leg input audit and JM2405 execution evidence for two opened windows."""
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / 'output/subing-adaptive-47/roll'
PLAN = 'a297fddca5e93cb67903da965b7559286fed29a597768e5fe6ed4743049312b6'
YEAR_PLAN = '27b8db00193f967426e27db55a74ecc1d3fd9d4d0e6262c13111c2fa0b5c68e9'
ARCHIVE = ROOT / 'output/newow-full-execution-inputs-20261202'
CONTRACT = 'JM2405'
WINDOWS = {'2023': ('2023-01-01', '2023-12-31'), '2024q1': ('2024-01-01', '2024-03-31')}
FIELDS = ('open', 'high', 'low', 'close', 'volume')
SHANGHAI = ZoneInfo('Asia/Shanghai')
D = Decimal


def check_plan(path=ROOT / 'docs/research/subing-adaptive-roll47.md'):
    registered, marker, _ = path.read_bytes().partition('\n## 结果\n'.encode())
    if not marker or sha256(registered).hexdigest() != PLAN:
        raise ValueError('ROLL47_PLAN')


def _native(bundle, targets):
    # Started with the already configured Plus interpreter. h5py only opens read handles.
    import h5py
    from app.backtest_center.plus_inputs import BASE_FILES, _bundle_file, _hash, _stat, engine_versions
    from app.backtest_center.execution_ticks import execution_tick

    root = Path(bundle).resolve(strict=True)
    common_files = tuple(_bundle_file(root, name, 'ROLL47_BASE_FILES') for name in BASE_FILES)
    before = tuple(_stat(p) for p in common_files)
    common = {p.name: _hash(p) for p in common_files}
    versions = engine_versions()
    results, files = [], {}
    with h5py.File(root / 'futures.h5', 'r') as daily:
        for item in targets:
            contract, day = item['contract'], item['day']
            result = dict(contract=contract, day=day)
            try:
                path = _bundle_file(root, f'h5/future/{contract}.h5', 'ROLL47_CONTRACT_FILE')
                if contract not in files:
                    files[contract] = (_stat(path), _hash(path))
                wanted = int(day.replace('-', ''))
                with h5py.File(path, 'r') as handle:
                    index, data = handle['index'], handle['data']
                    dates = index['date']
                    pos = dates.searchsorted(wanted)
                    if pos >= len(dates) or int(dates[pos]) != wanted:
                        raise ValueError('ROLL47_MISSING_NATIVE_DAY')
                    first = int(index[pos]['line_no'])
                    last = int(index[pos + 1]['line_no']) if pos + 1 < len(index) else len(data)
                    if not 0 <= first < last <= len(data):
                        raise ValueError('ROLL47_NATIVE_INDEX')
                    selected = data[first:last]
                native_days = daily[contract]
                stamps = native_days['datetime']
                pos = stamps.searchsorted(wanted * 1_000_000)
                if pos >= len(stamps) or int(stamps[pos]) // 1_000_000 != wanted:
                    raise ValueError('ROLL47_MISSING_NATIVE_DAILY')
                daily_row = native_days[pos]
                if _stat(path) != files[contract][0]:
                    raise ValueError('ROLL47_NATIVE_DRIFT')
                result.update(status='READABLE', part_sha256=files[contract][1],
                              session_slice_sha256=sha256(selected.tobytes()).hexdigest(),
                              daily_slice_sha256=sha256(daily_row.tobytes()).hexdigest(),
                              native_tick=str(execution_tick(item['product'], date.fromisoformat(day))),
                              daily={k: str(daily_row[k]) for k in ('limit_down', 'limit_up', 'settlement',
                                                                    'prev_settlement', 'close')},
                              rows=[[int(row['datetime']), int(row['trading_date']), *(str(row[k]) for k in FIELDS),
                                     str(row['total_turnover']), str(row['open_interest'])] for row in selected])
            except (OSError, ValueError, KeyError) as error:
                result.update(status='UNREADABLE',
                              diagnostic=str(error) if str(error).startswith('ROLL47_') else type(error).__name__)
            results.append(result)
    if tuple(_stat(p) for p in common_files) != before:
        raise ValueError('ROLL47_BASE_FILES_DRIFT')
    return dict(common=common, versions=versions, days=results, source='rqalpha_plus_local_bundle',
                qualification='TRIAL', catalog_lineage_authority=False)


if __name__ == '__main__' and sys.argv[1:2] == ['plus-reader']:
    check_plan()
    print(json.dumps(_native(sys.argv[2], json.load(sys.stdin)), sort_keys=True, allow_nan=False))
    sys.exit(0)


from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_coverage44 as frozen
from scripts.research import subing_phase2_coverage as coverage
from scripts.research.subing_phase2_execution_inventory import document
from scripts.research.subing_original_intraday29 import Turnover
from guiyi_quant.subing_original.account import ExecutionMinute
from guiyi_quant.subing_original_risk23 import InstrumentDay


@dataclass(frozen=True)
class JMExecutionInput:
    minutes: tuple[ExecutionMinute, ...]
    calendar: tuple[InstrumentDay, ...]
    settlement: dict[date, Decimal]
    turnover: dict[datetime, Decimal | None]
    turnover_packets: tuple[dict, ...]
    sources: dict
    physical_settlement: dict[tuple[str, date], Decimal]
    physical_turnover: dict[tuple[str, datetime], Decimal | None]
    rank1_by_day: dict[date, str]
    turnover_gaps: tuple[tuple[str, date, datetime], ...]


@contextmanager
def readonly_market():
    settings, _ = coverage.load_private_readonly_settings(Path.home() /
                                                          'Library/Application Support/GuiyiQuant/project.env')
    root = Path(settings['GUIYI_CANONICAL_DATA_ROOT'])
    engine = coverage.create_engine(coverage.normalize_database_url(settings['DATABASE_URL']),
                                      connect_args={'connect_timeout': 5})
    try:
        with coverage.Session(engine, autoflush=False) as db, coverage.readonly_transaction(db, timeout_seconds=300):
            market = coverage.MarketDataService(coverage.MarketCatalog(db, root), coverage.CanonicalMonthlyStore(root))
            market.replay_coverage = coverage.DatabaseCoverageSource(db, ROOT / 'data/universe/product_window_starts.csv',
                                                                     reuse_session_windows=True)
            yield market
    finally:
        engine.dispose()


def store(value, kind):
    raw = json.dumps(_wire(value), ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
    path = OUTPUT / kind / (sha256(raw).hexdigest() + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as file:
            file.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('ROLL47_OUTPUT_DRIFT')
    return path


def _bounds(window):
    return tuple(map(date.fromisoformat, WINDOWS[window]))


def _archive(window):
    from scripts.research import subing_phase2_replay_inputs as execution

    archive = execution.load_archive(ARCHIVE, frozen.TRADING_PRODUCTS, *_bounds(window))
    _, shared, _, _ = frozen._source(ROOT, window)
    if archive.source_hashes != shared['execution_source_hashes']:
        raise ValueError('ROLL47_EXECUTION_ARCHIVE_DRIFT')
    return archive, shared


def _canonical_day(market, product, contract, day):
    freq = coverage.BarFrequency.M1
    sessions = market.session_windows(symbol=product, trading_day=day)
    if not sessions:
        raise ValueError('ROLL47_MISSING_SESSION')
    expected = market.expected_contract_replay_endpoints(symbol=product, contract=contract, frequency=freq,
                                                         trading_day=day, cutoff=sessions[-1].end, since=day)
    if not expected or any(d != day for _, d in expected):
        raise ValueError('ROLL47_CALENDAR_DAY')
    return sessions, expected


def _capture_jm_day(market, archive, contract, day):
    from app.market_data.domain import SeriesKind, SeriesQuery
    from app.market_data.research_inputs import validate_series

    sessions, expected = _canonical_day(market, 'jm', contract, day)
    terms = archive.terms[contract, day]
    fact = terms.facts
    if terms.maximum_qty is None or terms.minimum_qty > terms.maximum_qty:
        raise ValueError('ROLL47_JM_SIZE')
    query = SeriesQuery(SeriesKind.CONTRACT, 'jm', coverage.BarFrequency.M1, sessions[0].start,
                        sessions[-1].end, contract=contract)
    series = market.query(query)
    validate_series(series, product='jm', contract=contract, frequency=coverage.BarFrequency.M1, expected=expected)
    records, gaps = [], []
    monitor = Turnover()
    for bar in series.bars:
        if (not fact.limit_down <= bar.low <= bar.high <= fact.limit_up
                or any(getattr(bar, key) % fact.tick_size for key in FIELDS[:4])):
            raise ValueError('ROLL47_JM_EXECUTION_PRICE')
        monitor, accepted = monitor.observe(low=bar.low, high=bar.high, amount=bar.turnover,
                                            volume=bar.volume, multiplier=fact.multiplier)
        if not accepted:
            gaps.append(dict(at=bar.bar_end, missing_amount=bar.turnover is None))
        records.append(bar.as_record())
    return dict(day=day, sessions=tuple(asdict(s) for s in sessions), terms=asdict(terms),
                query_sha256=payload_hash(series.request_identity), bar_sha256=payload_hash(records),
                minute_count=len(records), gaps=gaps, bars=records)


def capture_jm():
    """Export the complete known JM2405 quarter from formal MDS including real amount."""
    check_plan()
    archive, shared = _archive('2024q1')
    since, through = _bounds('2024q1')
    expected_segment, = [s for s in shared['minute_evidence']['jm'] if s['rank1']]
    result, values = [], []
    with readonly_market() as market:
        calendar = [day for day, opened in market.calendar_day_facts(symbol='jm', since=since, through=through) if opened]
        if len(calendar) != 58 or (str(calendar[0]), str(calendar[-1])) != (
                expected_segment['since'], expected_segment['through']):
            raise ValueError('ROLL47_JM_CALENDAR')
        owner, = coverage.ActualDominantResearchSegmentLoader(market).owner_segments(symbol='jm', since=since,
                                                                                   through=through)
        if owner.contract != CONTRACT or not owner.start_trading_day <= calendar[0] <= calendar[-1] <= owner.end_trading_day:
            raise ValueError('ROLL47_JM_RANK1')
        for day in calendar:
            if archive.owners.get(('jm', day)) != CONTRACT:
                raise ValueError('ROLL47_JM_ARCHIVE_RANK1')
            proof = _capture_jm_day(market, archive, CONTRACT, day)
            values.extend(proof['bars'])
            result.append(proof)
        lineage = market.contract_source_evidence(symbol='jm', contract=CONTRACT, frequency=coverage.BarFrequency.M1,
                                                  before=result[-1]['sessions'][-1]['end'])
    identity = payload_hash(values)
    if identity != expected_segment['bar_sha256'] or len(values) != expected_segment['endpoint_count']:
        raise ValueError('ROLL47_JM_FROZEN_MINUTE_DRIFT')
    return _wire(dict(plan=PLAN, contract=CONTRACT, market='CANONICAL', span=WINDOWS['2024q1'],
                      terms_sources=archive.source_hashes, lineage=lineage, bar_sha256=identity, days=result))


def _check_year_plan():
    raw = (ROOT / 'docs/research/subing-adaptive-roll47.md').read_bytes()
    _, _, tail = raw.partition('\n## JM 2023 年度快照约定\n'.encode())
    registered, marker, _ = tail.partition('\n## JM 2023 年度快照结果\n'.encode())
    if not marker or sha256(registered).hexdigest() != YEAR_PLAN:
        raise ValueError('ROLL47_JM_YEAR_PROTOCOL')


def capture_jm_2023():
    """Freeze four rank1 legs and the three contemporaneous outgoing Canonical legs."""
    check_plan()
    _check_year_plan()
    archive, shared = _archive('2023')
    since, through = _bounds('2023')
    segments = shared['minute_evidence']['jm']
    days, lineage, rank1_by_day = [], {}, {}
    with readonly_market() as market:
        calendar = [d for d, opened in market.calendar_day_facts(symbol='jm', since=since, through=through) if opened]
        current = {item.trade_date: item.contract for item in market.main_contracts(symbol='jm', since=since, through=through)}
        for old in segments:
            first, last = map(date.fromisoformat, (old['since'], old['through']))
            contract, rank1 = old['contract'], old['rank1']
            selected = [d for d in calendar if first <= d <= last]
            records = []
            if not selected or old['status'] != 'VERIFIED' or not rank1 and len(selected) != 1:
                raise ValueError('ROLL47_JM_YEAR_SEGMENT_SCOPE')
            for day in selected:
                if (current.get(day) != archive.owners.get(('jm', day)) or (current[day] == contract) is not rank1
                        or rank1 and day in rank1_by_day):
                    raise ValueError('ROLL47_JM_YEAR_RANK1')
                if rank1:
                    rank1_by_day[day] = contract
                else:
                    previous = market.previous_trading_day('jm', day)
                    if current.get(previous) != contract:
                        raise ValueError('ROLL47_JM_YEAR_OUTGOING')
                proof = _capture_jm_day(market, archive, contract, day)
                days.append(dict(proof, contract=contract, rank1=rank1))
                records.extend(proof['bars'])
            if len(records) != old['endpoint_count'] or payload_hash(records) != old['bar_sha256']:
                raise ValueError('ROLL47_JM_YEAR_SEGMENT_DRIFT')
            lineage[f'{contract}:{old["since"]}:{rank1}'] = market.contract_source_evidence(
                symbol='jm', contract=contract, frequency=coverage.BarFrequency.M1, before=proof['sessions'][-1]['end'])
    if len(calendar) != 242 or set(rank1_by_day) != set(calendar) or len(days) != 245:
        raise ValueError('ROLL47_JM_YEAR_COVERAGE')
    days.sort(key=lambda row: (row['day'], not row['rank1'], row['contract']))
    return _wire(dict(plan=PLAN, supplemental_plan=YEAR_PLAN, market='CANONICAL', span=WINDOWS['2023'],
                      terms_sources=archive.source_hashes, lineage=lineage,
                      bar_sha256=payload_hash([bar for row in days for bar in row['bars']]), days=days))


def read_jm(digest, *, window='2024q1'):
    """Restore typed execution and turnover from the content-addressed Canonical snapshot."""
    from guiyi_quant.paper import FeeSchedule
    from guiyi_quant.subing_inputs import ExecutionBar, ExecutionFacts, StrategyBar
    from guiyi_quant.subing_original_risk23 import SessionProof

    check_plan()
    if window not in WINDOWS:
        raise ValueError('ROLL47_JM_SNAPSHOT_WINDOW')
    annual = window == '2023'
    if annual:
        _check_year_plan()
    if len(digest) != 64 or not set(digest) <= set('0123456789abcdef'):
        raise ValueError('ROLL47_JM_SNAPSHOT_IDENTITY')
    raw = (OUTPUT / 'jm' / (digest + '.json')).read_bytes()
    if sha256(raw).hexdigest() != digest:
        raise ValueError('ROLL47_JM_SNAPSHOT_DRIFT')
    frozen = json.loads(raw)
    if (frozen['plan'] != PLAN or frozen['market'] != 'CANONICAL' or tuple(frozen['span']) != WINDOWS[window]
            or (frozen.get('supplemental_plan') != YEAR_PLAN if annual else frozen.get('contract') != CONTRACT)):
        raise ValueError('ROLL47_JM_SNAPSHOT_SCOPE')
    calendar, minutes, packets, turnover_gaps = [], [], [], []
    settlement, turnover = {}, {}
    physical_settlement, physical_turnover, rank1_by_day = {}, {}, {}
    for proof in frozen['days']:
        day = date.fromisoformat(proof['day'])
        contract, rank1 = (proof['contract'], proof['rank1']) if annual else (CONTRACT, True)
        terms, records = proof['terms'], proof['bars']
        identity = payload_hash(records)
        if (identity != proof['bar_sha256'] or len(records) != proof['minute_count']
                or (contract, day) in physical_settlement or rank1 and day in rank1_by_day or type(rank1) is not bool):
            raise ValueError('ROLL47_JM_DAY_SNAPSHOT_DRIFT')
        sessions = tuple((datetime.fromisoformat(s['start']), datetime.fromisoformat(s['end'])) for s in proof['sessions'])
        known = sessions[0][0] - timedelta(microseconds=1)
        source = payload_hash((digest, proof['day'], proof['query_sha256'], identity))
        calendar.append(InstrumentDay(contract, tuple(SessionProof(day, start, end, known, source)
                                                       for start, end in sessions)))
        fees = terms['facts']['fees']
        money = {k: D(v) for k, v in terms['facts'].items()
                 if k not in ('fees', 'physical_contract', 'trading_day', 'source_id')}
        if (terms['facts']['physical_contract'], terms['facts']['trading_day']) != (contract, proof['day']):
            raise ValueError('ROLL47_JM_DATED_TERMS_IDENTITY')
        facts = ExecutionFacts(contract, day, **money, source_id=terms['facts']['source_id'], fees=FeeSchedule(
            **{k: D(v) for k, v in fees.items() if k != 'source_id'}, source_id=fees['source_id']))
        physical_settlement[contract, day] = D(terms['settlement'])
        if rank1:
            settlement[day] = physical_settlement[contract, day]
            rank1_by_day[day] = contract
        amounts = []
        for row in records:
            at = datetime.fromisoformat(row['bar_end'])
            if (contract, at) in physical_turnover or row['trading_day'] != proof['day']:
                raise ValueError('ROLL47_JM_MINUTE_SNAPSHOT_CLOCK')
            start = next(s for s, e in sessions if s < at <= e)
            bar = StrategyBar('jm', contract, '1m', at, day, *(D(row[k]) for k in FIELDS),
                              None if row['open_interest'] is None else D(row['open_interest']),
                              source + ':' + at.isoformat(), at, session_open_at=start,
                              session_close_at=sessions[-1][1])
            minutes.append(ExecutionMinute(ExecutionBar(bar, facts), at, known, rank1, terms['minimum_qty'], terms['maximum_qty']))
            physical_turnover[contract, at] = None if row['turnover'] is None else D(row['turnover'])
            if rank1:
                turnover[at] = physical_turnover[contract, at]
            amounts.append(row['turnover'])
        if rank1:
            packets.append(dict(day=proof['day'], query=proof['query_sha256'], amounts=amounts, physical=identity))
        turnover_gaps.extend((contract, day, datetime.fromisoformat(item['at'])) for item in proof['gaps'])
    counts = (83805, 245, 242, 82770) if annual else (19770, 58, 58, 19770)
    if ((len(minutes), len(calendar), len(settlement), len(turnover)) != counts
            or any(a >= b for a, b in zip(turnover, list(turnover)[1:]))
            or payload_hash([bar for d in frozen['days'] for bar in d['bars']]) != frozen['bar_sha256']):
        raise ValueError('ROLL47_JM_SNAPSHOT_COVERAGE')
    if annual:
        minutes.sort(key=lambda minute: (minute.execution.bar.bar_end, not minute.active_rank1))
    return JMExecutionInput(tuple(minutes), tuple(calendar), settlement, turnover, tuple(packets),
                            dict(snapshot=digest, physical=frozen['bar_sha256'], lineage=frozen['lineage'],
                                 terms=frozen['terms_sources'], clock='HISTORICAL_COMPLETION_PROXY'),
                            physical_settlement, physical_turnover, rank1_by_day, tuple(turnover_gaps))


def _plus_read(targets):
    from app.api.workstation_settings import PROFILE, profile
    from app.runtime_handover import runtime_directory

    values, profile_sha = profile(runtime_directory() / PROFILE)
    executable = values['GUIYI_BACKTEST_PLUS_PYTHON']
    bundle = values['GUIYI_BACKTEST_PLUS_BUNDLE']
    args = (executable, '-B', '-m', 'scripts.research.subing_adaptive_roll47', 'plus-reader', bundle)
    proc = subprocess.run(args, cwd=ROOT, input=json.dumps(targets), text=True, capture_output=True, timeout=240)
    if proc.returncode:
        raise ValueError('ROLL47_PLUS_READER_FAILURE')
    return dict(json.loads(proc.stdout), profile_sha256=profile_sha)


def verify_native(target, native):
    """Recalculate raw native requirements, keeping lineage and authoritative status separate."""
    if native.get('status') != 'READABLE':
        return dict(status='NATIVE_UNREADABLE', reasons=[native.get('diagnostic')])
    reasons = Counter()
    if (native['contract'], native['day']) != (target['contract'], target['day']):
        raise ValueError('ROLL47_NATIVE_SCOPE')
    if len(native['rows']) != len(target['expected']):
        reasons['ENDPOINT_COUNT'] += 1
    if not target['daily']:
        reasons['DATED_LIMITS_UNPROVEN'] += 1
        limits = None
    else:
        low, high, settle, prev, close = map(D, target['daily'])
        limits = low, high
        if (low, high, settle, prev, close) != tuple(D(native['daily'][key]) for key in
                ('limit_down', 'limit_up', 'settlement', 'prev_settlement', 'close')):
            reasons['NATIVE_DAILY_ARCHIVE_DISAGREEMENT'] += 1
    tick = D(native['native_tick'])
    if not tick.is_finite() or tick <= 0:
        reasons['EXECUTION_TICK_UNPROVEN'] += 1
    elif target['tick'] is not None and tick != D(target['tick']):
        reasons['DATED_TICK_ARCHIVE_DISAGREEMENT'] += 1
    day = int(target['day'].replace('-', ''))
    for wanted, row in zip(target['expected'], native['rows']):
        if row[0] != wanted or row[1] not in (0, day):
            reasons['WRONG_TRADING_CLOCK'] += 1
        o, h, lo, c, volume, amount, oi = map(D, row[2:])
        if not all(v.is_finite() for v in (o, h, lo, c, volume, amount, oi)):
            reasons['NONFINITE_VALUE'] += 1
            continue
        if not 0 < lo <= min(o, c) <= max(o, c) <= h or min(volume, amount, oi) < 0:
            reasons['OHLCV_ENVELOPE'] += 1
        if volume != volume.to_integral_value() or oi != oi.to_integral_value():
            reasons['FRACTIONAL_VOLUME_OR_INTEREST'] += 1
        if tick.is_finite() and tick > 0 and any(price % tick for price in (o, h, lo, c)):
            reasons['OFF_TICK_GRID'] += 1
        if limits and (lo < limits[0] or h > limits[1]):
            reasons['OUTSIDE_DATED_LIMITS'] += 1
    return dict(status='VERIFIED_NATIVE_STRUCTURE' if not reasons else 'NATIVE_STRUCTURE_GAP',
                reasons=dict(reasons), rows=len(native['rows']), native_tick=native['native_tick'])


def compare_overlap(canonical, native):
    counts = Counter()
    for current, original in zip(canonical, native, strict=True):
        clock = current['bar_end'] if isinstance(current['bar_end'], datetime) else datetime.fromisoformat(current['bar_end'])
        end = clock.astimezone(SHANGHAI)
        day = int(str(current['trading_day']).replace('-', ''))
        if int(end.strftime('%Y%m%d%H%M%S')) != original[0] or original[1] not in (0, day):
            counts['trading_clock'] += 1
        for name, value in zip((*FIELDS, 'turnover', 'open_interest'), original[2:], strict=True):
            if current[name] is None or D(current[name]) != D(value):
                counts[name] += 1
    return dict(ohlcv_matches=not any(counts[name] for name in (*FIELDS, 'trading_clock')),
                difference_counts=dict(counts))


def _day_targets(market, archive, shared, window, daily):
    rows = []
    for product, evidence in shared['minute_evidence'].items():
        for old in (s for s in evidence if not s['rank1']):
            contract, day = old['contract'], date.fromisoformat(old['since'])
            previous = market.previous_trading_day(product, day)
            if not _bounds(window)[0] <= previous < day:
                raise ValueError('ROLL47_OUTGOING_PREVIOUS_SCOPE')
            owner_rows = tuple(market.main_contracts(symbol=product, since=previous, through=day))
            owners = {item.trade_date: item.contract for item in owner_rows}
            if (len(owner_rows) != 2 or owners.get(previous) != contract or not owners.get(day)
                    or owners[day] == contract or archive.owners.get((product, day)) != owners[day]
                    or archive.owners.get((product, previous)) != contract):
                raise ValueError('ROLL47_OUTGOING_RANK1_DRIFT')
            sessions, expected = _canonical_day(market, product, contract, day)
            terms = archive.terms.get((contract, day))
            canonical, source, diagnostic = None, None, None
            try:
                bars, _ = coverage.read_range(market, product, contract, coverage.BarFrequency.M1, day, day,
                                              sessions[-1].end, expected)
                canonical = [bar.as_record() for bar in bars]
                source = market.contract_source_evidence(symbol=product, contract=contract,
                                                         frequency=coverage.BarFrequency.M1, before=sessions[-1].end)
                if old['status'] == 'VERIFIED' and payload_hash(canonical) != old['bar_sha256']:
                    raise ValueError('ROLL47_CANONICAL_DRIFT')
            except coverage.DATA_ERRORS as error:
                diagnostic = coverage.diagnostic(error)
            rows.append(dict(window=window, day=str(day), product=product, contract=contract,
                             previous_rank1_day=previous, next_rank1_contract=owners[day],
                             expected=[int(at.astimezone(SHANGHAI).strftime('%Y%m%d%H%M%S')) for at, _ in expected],
                             daily=daily.get((contract, day)), tick=str(terms.facts.tick_size) if terms else None,
                             canonical=canonical, lineage=source, canonical_diagnostic=diagnostic,
                             frozen_status=old['status']))
    return rows


def execution_inventory(archive, shared, targets):
    """Return contracts and precise gaps for formal execution input, before strategy or account gates."""
    results = {}
    unavailable = {(t['contract'], date.fromisoformat(t['day'])) for t in targets if t['canonical'] is None}
    for product, evidence in shared['minute_evidence'].items():
        items = []
        for row in evidence:
            contract = row['contract']
            if not row['rank1']:
                key = contract, date.fromisoformat(row['since'])
                terms = archive.terms.get(key)
                items.append(dict(contract=contract, day=row['since'], rank1=False,
                                  canonical=key not in unavailable,
                                  size_proven=bool(terms and terms.maximum_qty is not None)))
                continue
            days = tuple(day for (p, day), c in sorted(archive.owners.items())
                         if p == product and c == contract and row['since'] <= str(day) <= row['through'])
            gaps = [day for day in days if (term := archive.terms.get((contract, day))) is None
                    or term.maximum_qty is None]
            if list(map(str, gaps)) != row['order_upper_days_unproven'] or not days:
                raise ValueError('ROLL47_RANK1_FROZEN_TERMS_DRIFT')
            items.append(dict(contract=contract, since=row['since'], through=row['through'], rank1=True,
                              canonical=row['status'] == 'VERIFIED', endpoint_count=row['endpoint_count'],
                              unknown_maximum=gaps, full_own_leg=row['status'] == 'VERIFIED' and not gaps))
        results[product] = items
    return results


def capture_roll():
    from scripts.research.subing_adaptive_portfolio44 import lc_market_order_evidence

    check_plan()
    own = {}
    targets = []
    manifests = {}
    archived_daily = document(ARCHIVE / 'native-daily-limits-settlement.json.gz', manifests)
    with readonly_market() as market:
        for window in WINDOWS:
            archive, shared = _archive(window)
            if manifests['native-daily-limits-settlement.json.gz'] != archive.source_hashes['native-daily-limits-settlement.json.gz']:
                raise ValueError('ROLL47_DATED_REFERENCE_DRIFT')
            since, through = _bounds(window)
            old_contracts = {r['contract'] for rows in shared['minute_evidence'].values() for r in rows if not r['rank1']}
            daily = {(c, date.fromisoformat(str(t))): tuple(map(str, (lo, hi, s, prev, close)))
                     for c, t, lo, hi, s, prev, close in archived_daily
                     if c in old_contracts and since <= date.fromisoformat(str(t)) <= through}
            rows = _day_targets(market, archive, shared, window, daily)
            own[window] = execution_inventory(archive, shared, rows)
            targets.extend(rows)
    if len(targets) != 52 or len({(r['contract'], r['day']) for r in targets}) != 52:
        raise ValueError('ROLL47_TARGET_COUNT')
    package = _plus_read([{k: r[k] for k in ('product', 'contract', 'day')} for r in targets])
    result = []
    for canonical, native in zip(targets, package.pop('days'), strict=True):
        audit = verify_native(canonical, native)
        overlap = None
        if canonical['canonical'] is not None and audit.get('rows') == len(canonical['canonical']):
            overlap = compare_overlap(canonical['canonical'], native['rows'])
        result.append(dict(window=canonical['window'], product=canonical['product'], contract=canonical['contract'],
                           day=canonical['day'], catalog_clock_sha256=payload_hash(canonical['expected']),
                           previous_rank1_day=canonical['previous_rank1_day'], next_rank1_contract=canonical['next_rank1_contract'],
                           dated_archive_prices=canonical['daily'], canonical_lineage=canonical['lineage'],
                           canonical_sha256=payload_hash(canonical['canonical']) if canonical['canonical'] else None,
                           canonical_diagnostic=canonical['canonical_diagnostic'],
                           native_package={k: v for k, v in native.items() if k != 'rows'},
                           native_audit=audit, overlap=overlap,
                           formal_pass=canonical['canonical'] is not None))
    complete = {window: [product for product, rows in inventory.items()
                         if all(row['full_own_leg'] if row['rank1'] else row['canonical'] and row['size_proven']
                                for row in rows)] for window, inventory in own.items()}
    return _wire(dict(plan=PLAN, native_lineage=package, dated_archive=manifests, inventory=own, windows=WINDOWS,
                      full_formal_execution_inputs=complete, lc_market_order_supplement=lc_market_order_evidence(), old_legs=result,
                      uses_plus_as_canonical=False, adaptive_account_replay=False))


def main(args):
    if args in (['jm'], ['jm-2023']):
        result = capture_jm() if args == ['jm'] else capture_jm_2023()
        print(store(result, 'jm'), sum(x['minute_count'] for x in result['days']),
              'gap_days', [x['day'] for x in result['days'] if x['gaps']])
    elif args == ['roll']:
        result = capture_roll()
        print(store(result, 'audit'), Counter(r['native_audit']['status'] for r in result['old_legs']))
    else:
        raise SystemExit('usage: subing_adaptive_roll47 jm | jm-2023 | roll')


if __name__ == '__main__':
    main(sys.argv[1:])
