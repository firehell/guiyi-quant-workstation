"""Materialize read-only JM indicator tapes for the eight opened walk46 test quarters."""
from argparse import ArgumentParser
from collections import Counter, defaultdict, deque
from dataclasses import asdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from sqlalchemy.exc import OperationalError

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_learning41 as learning
from scripts.research import subing_adaptive_universe47 as universe
from scripts.research import subing_adaptive_walk46 as walk


ROOT = universe.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-50/tapes'
PLAN = '6815b87a4300530389a0822152805d6ac7f19bfaf704ed2a5dbdf2280a7268bd'
SCHEMA = universe.SCHEMA
FREQUENCIES = universe.FREQUENCIES
FIRST, LAST = date(2023, 4, 1), date(2026, 3, 31)
WINDOWS = {n: (train, first, end) for n, train, first, end in walk.periods() if 2 <= n <= 9}
DAY, DT, D = date.fromisoformat, datetime.fromisoformat, Decimal


def _require(condition, label):
    if not condition:
        raise ValueError('TAPES50_' + label)


def check_plan():
    raw = (ROOT / 'docs/research/subing-adaptive-tapes50.md').read_bytes()
    protocol, marker, _ = raw.partition('\n## 结果\n'.encode())
    _require(marker and sha256(protocol).hexdigest() == PLAN and
             tuple(WINDOWS) == tuple(range(2, 10)) and WINDOWS[2][0] == FIRST and WINDOWS[9][2] == LAST,
             'PROTOCOL')
    walk.check()


def _locked_walk():
    receipt = walk.archive.load('walk46_inputs', walk.TAPE)
    _require(receipt['protocol'] == walk.PLAN and receipt['calendar'][-1][0] == str(LAST) and
             all(walk.SINCE <= DAY(day) <= LAST for day, _ in receipt['calendar']), 'WALK46_SCOPE')
    return receipt


def _check_rank1(market, locked):
    days = _wire(tuple((day, is_open) for day, is_open in
                       market.calendar_day_facts(symbol='jm', since=walk.SINCE, through=LAST)))
    _require(days == locked['calendar'], 'CALENDAR_CHANGED')
    owners = universe.phase2.ActualDominantResearchSegmentLoader(market).owner_segments(
        symbol='jm', since=walk.SINCE, through=LAST,
    )
    _require(_wire([asdict(owner) for owner in owners]) ==
             [row['owner'] for row in locked['segments']], 'OWNER_RANK1_CHANGED')
    _require([day for segment in locked['segments'] for day in segment['days']] ==
             [day for day, is_open in days if is_open], 'MAPPING_DAY_COVERAGE')
    opened = {DAY(day) for day, active in days if active}
    for fold, (_, first, end) in WINDOWS.items():
        day = min(day for day in opened if first <= day <= end)
        wall = market.session_windows(symbol='jm', trading_day=day)[0].start
        _require(wall == DT(locked['sessions'][str(fold)]), 'TEST_SESSION_CHANGED')


def _fifteen_identity(frequency, frozen):
    if frequency['status'] != 'VERIFIED':
        return False
    bars = frequency['bars']
    ready = [row for row in bars if row['factor_ready']]
    fields = ('bar_end', 'confirmed_at', 'trading_day', 'high', 'low', 'close', 'dif', 'dea')
    current = _wire([{key: row[key] for key in fields} for row in ready])
    previous = frozen['ready']
    _require(len(bars) == frozen['observed'] and current == previous and
             frequency['raw_sha256'] == frozen['bars'], 'WALK46_PHYSICAL_15M_CHANGED')
    return True


def _segment(market, frozen):
    days = [DAY(day) for day in frozen['days'] if DAY(day) >= FIRST]
    _require(days and days[-1] <= LAST and all(DAY(day) <= LAST for day in frozen['days']), 'SEGMENT_SCOPE')
    first, last = days[0], days[-1]
    contract = frozen['contract']
    fact = market.catalog.contract_fact('jm', contract)
    _require(fact.listed_date <= first <= last < fact.expired_date, 'CONTRACT_LIFECYCLE')
    if frozen['status'] == 'VERIFIED':
        frequencies = {name: universe._frequency(market, 'jm', contract, name, fact.listed_date, first, last,
                                                payload_hash(tuple(days)), None) for name in FREQUENCIES}
        match = _fifteen_identity(frequencies['15m'], frozen)
    else:
        frequencies = {name: dict(status='BLOCKED_WALK46_INPUT', bars=[]) for name in FREQUENCIES}
        match = False
    return dict(schema=SCHEMA, protocol=PLAN, source_44=None, source_walk46=walk.TAPE, window='opened_walk46_50',
                product='jm', physical_contract=contract, listed_date=fact.listed_date, owned_since=first,
                owned_through=last, confirmed_clock='OFFLINE_BAR_END_PLUS_1US',
                rank1_sha256=payload_hash(frozen['owner']), rank1_trading_days_sha256=payload_hash(days),
                walk46_15m_verified=match, frequencies=frequencies,
                crossings={name: universe._crosses('jm', contract, name, frequencies) for name in FREQUENCIES})


def _stored(folder, value):
    raw = universe._bytes(value)
    digest = sha256(raw).hexdigest()
    path = folder / (digest + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        universe._atomic(path, raw)
    _require(path.read_bytes() == raw, 'OUTPUT_DIGEST')
    return digest


def _read(path, digest):
    raw = path.read_bytes()
    _require(sha256(raw).hexdigest() == digest, 'READBACK_DIGEST')
    return json.loads(raw)


def _receipt(frozen):
    first = max(frozen['days'][0], str(FIRST))
    return OUTPUT / 'segments' / f'{frozen["contract"]}-{first}-{frozen["days"][-1]}' / 'receipt.json'


def load_segment(receipt_path):
    """Load one raw 47A-shaped physical tape, without using it as a fold signal tape."""
    path = Path(receipt_path)
    receipt = json.loads(path.read_bytes())
    digest = receipt['sha256']
    _require(receipt['schema'] == SCHEMA and receipt['protocol'] == PLAN and len(digest) == 64 and
             set(digest) <= set('0123456789abcdef'), 'SEGMENT_RECEIPT')
    segment = _read(path.parent / (digest + '.json'), digest)
    _require(segment['schema'] == SCHEMA and segment['protocol'] == PLAN and segment['source_walk46'] == walk.TAPE,
             'SEGMENT_IDENTITY')
    return segment


def build_segments(market, locked):
    """Capture each authorized physical segment once. Verified material resumes by content hash."""
    _check_rank1(market, locked)
    paths = []
    for frozen in locked['segments']:
        if frozen['days'][-1] < str(FIRST):
            continue
        path = _receipt(frozen)
        if path.exists():
            stored = load_segment(path)
        else:
            try:
                stored = _segment(market, frozen)
            except universe.phase2.DATA_ERRORS as error:
                first = max(frozen['days'][0], str(FIRST))
                stored = dict(schema=SCHEMA, protocol=PLAN, source_walk46=walk.TAPE, window='opened_walk46_50',
                              product='jm', physical_contract=frozen['contract'], owned_since=first,
                              owned_through=frozen['days'][-1], walk46_15m_verified=False,
                              diagnostic=universe.phase2.diagnostic(error),
                              frequencies={f: dict(status='BLOCKED_MARKET_SOURCE', bars=[]) for f in FREQUENCIES},
                              crossings={f: [] for f in FREQUENCIES})
            except ValueError as error:
                if str(error) != 'TAPES50_WALK46_PHYSICAL_15M_CHANGED':
                    raise
                first = max(frozen['days'][0], str(FIRST))
                stored = dict(schema=SCHEMA, protocol=PLAN, source_walk46=walk.TAPE, window='opened_walk46_50',
                              product='jm', physical_contract=frozen['contract'], owned_since=first,
                              owned_through=frozen['days'][-1], walk46_15m_verified=False, diagnostic=str(error),
                              frequencies={f: dict(status='BLOCKED_WALK46_PARITY', bars=[]) for f in FREQUENCIES},
                              crossings={f: [] for f in FREQUENCIES})
            digest = _stored(path.parent, stored)
            receipt = dict(schema=SCHEMA, protocol=PLAN, sha256=digest, coverage=universe._describe(stored))
            universe._atomic(path, universe._bytes(receipt))
        print(stored['physical_contract'], stored['owned_since'], stored['owned_through'],
              stored['walk46_15m_verified'], {f: v['status'] for f, v in stored['frequencies'].items()}, flush=True)
        paths.append(path)
        market.release_decoded_read_caches()
    return paths


def _half(points, target):
    at, height = target['at'], target['height']
    last = points[-1][1] if points else None
    _require(last is None or last < at, 'REFERENCE_CLOCK')
    known = dict(verdict='UNPROVEN', count=len(points), last_reference=last, ratio=None,
                 reason='INSUFFICIENT_CROSSES', references_sha256=payload_hash([p[2] for p in points]))
    if not height:
        return dict(known, reason='BACKGROUND_SCOPE_OR_COMPLETION_UNPROVEN')
    if len(points) < 20:
        return known
    baseline = median(p[0] for p in points)
    if baseline <= 0:
        return dict(known, reason='ZERO_REFERENCE_MEDIAN')
    ratio = target['values']['price']/baseline
    near, far = ratio <= Fraction(1, 2), ratio >= 2
    return dict(known, verdict='NEAR' if near else 'FAR' if far else 'UNPROVEN',
                reason='AT_MOST_HALF' if near else 'AT_LEAST_TWICE' if far else 'INSIDE_MEDIAN_BAND',
                ratio=str(ratio), median=str(baseline))


def _fold_crosses(segment, frequency, *, train, first, through, session):
    rows = [r for r in segment['frequencies'][frequency]['bars'] if DAY(r['trading_day']) <= through]
    expected = {DT(row['bar_end']): row for row in segment['crossings'][frequency]
                if train <= DAY(row['trading_day']) <= through}
    if not expected:
        return [], []
    epochs = defaultdict(list)
    for row in rows:
        if row['quality'] == 'VERIFIED':
            epochs[row['epoch']].append(row)
    training, testing = [], []
    for physical in epochs.values():
        dates = {DT(row['bar_end']): row for row in physical}
        previous = deque(maxlen=20)
        cross = learning.market_crosses(physical, contract=segment['physical_contract'], frequency=frequency,
                                         source=segment['rank1_sha256'])
        for target in cross:
            day = target['trading_day']
            if day < train:
                continue
            at, known = target['at'], target['known_at']
            if day < first:
                _require(known < session, 'FOLD_TRAIN_CHRONOLOGY')
            else:
                _require(at >= session, 'FOLD_TEST_CHRONOLOGY')
            source = dates[at]['source']
            if at in expected:
                item = expected.pop(at)
                _require(D(item['height']) == target['height'] and item['direction'] == target['side'] and
                         DT(item['confirmed_at']) == known and item['source'] == source, 'FOLD_EVENT_IDENTITY')
                result = dict(item, half_median=_half(previous, target),
                              relative04=dict(verdict='UNPROVEN', reason='FOLD_CANDIDATE_NOT_EVALUATED'),
                              fold_phase='TRAIN' if day < first else 'TEST')
                (training if day < first else testing).append(_wire(result))
            previous.append((target['values']['price'], known, source))
    _require(not expected, 'FOLD_MISSED_EVENT')
    return training, testing


def _segment_member(receipt_path, segment, frozen, *, train, first, through, session):
    phase, gaps, eligible = {}, [], set()
    for f, item in segment['frequencies'].items():
        trained, tested = _fold_crosses(segment, f, train=train, first=first, through=through, session=session)
        owned = [row for row in item['bars'] if row['phase'] == 'OWNED' and train <= DAY(row['trading_day']) <= through]
        excluded = [dict(bar_end=row['bar_end'], trading_day=row['trading_day'],
                         reason=row['quality'] if row['quality'] != 'VERIFIED' else 'FACTOR_WARMUP')
                    for row in owned if row['quality'] != 'VERIFIED' or not row['factor_ready']]
        required = [day for day in frozen['days'] if train <= DAY(day) <= through]
        actual = list(dict.fromkeys(row['trading_day'] for row in owned))
        status = 'VERIFIED' if actual == required and not excluded else 'INCOMPLETE'
        if status == 'VERIFIED':
            eligible.add(f)
        else:
            gaps.append(dict(frequency=f, status=item['status'], missing_days=sorted(set(required)-set(actual)),
                             excluded=excluded))
        if f == '15m' and segment['walk46_15m_verified'] and status == 'VERIFIED' and actual and DAY(actual[-1]) >= first:
            ready = [r for r in frozen['ready'] if DAY(r['trading_day']) <= through]
            active = max(DAY(frozen['days'][0]), first)
            old = walk.classify(ready, segment['physical_contract'], frozen['bars'], train, first,
                                active, through, session)
            compare = [(row['at'], row['known_at'], row['day'], row['side'], row['base']) for row in old]
            actual_base = [(DT(row['bar_end']), DT(row['confirmed_at']), DAY(row['trading_day']),
                            row['direction'], row['half_median']['verdict']) for row in tested]
            _require(compare == actual_base, 'FOLD_WALK46_15M_ACTION_PARITY')
        phase[f] = dict(status=status, owned_train_bars=sum(DAY(r['trading_day']) < first for r in owned),
                        owned_test_bars=sum(DAY(r['trading_day']) >= first for r in owned),
                        source_last_confirmed_at=item['bars'][-1]['confirmed_at'] if item['bars'] and
                        item['bars'][-1]['quality'] == 'VERIFIED' else None,
                        training_crossings=trained, test_crossings=tested)
    return dict(physical_contract=segment['physical_contract'],
                receipt=str(receipt_path.relative_to(OUTPUT)),
                sha256=json.loads(receipt_path.read_bytes())['sha256'],
                source_first_owned=frozen['days'][0], source_last_owned=frozen['days'][-1],
                rank1_retirement_observed=DAY(frozen['days'][-1]) < LAST,
                first_owned=max(segment['owned_since'], str(train)), last_owned=min(segment['owned_through'], str(through)),
                complete_frequencies=sorted(eligible), quality_gaps=gaps, frequencies=phase)


def build_folds(locked, numbers=None):
    """Build 47A-compatible fold views after capturing the source segments."""
    numbers = tuple(WINDOWS) if numbers is None else tuple(numbers)
    _require(set(numbers) <= WINDOWS.keys() and len(set(numbers)) == len(numbers), 'FOLD_ARGUMENTS')
    opened = [DAY(day) for day, active in locked['calendar'] if active]
    for number in numbers:
        train, first, through = WINDOWS[number]
        required = [str(day) for day in opened if train <= day <= through]
        test_days = [day for day in required if DAY(day) >= first]
        session = DT(locked['sessions'][str(number)])
        members, actual, missing = [], [], []
        for frozen in locked['segments']:
            covered = [day for day in frozen['days'] if train <= DAY(day) <= through]
            if not covered:
                continue
            path = _receipt(frozen)
            if not path.exists():
                missing.extend(covered)
                continue
            actual.extend(covered)
            segment = load_segment(path)
            members.append(_segment_member(path, segment, frozen, train=train, first=first, through=through,
                                           session=session))
        reported = [k for k in required if k in (set(actual) | set(missing))]
        _require(reported == required and len(actual) + len(missing) == len(required), 'FOLD_DAY_COVERAGE')
        totals = {}
        for freq in FREQUENCIES:
            rows = [m['frequencies'][freq] for m in members]
            verdicts = Counter(c['half_median']['verdict'] for row in rows for c in row['test_crossings'])
            totals[freq] = dict(train_bars=sum(row['owned_train_bars'] for row in rows),
                                test_bars=sum(row['owned_test_bars'] for row in rows),
                                test_half_median=dict(verdicts),
                                train_crosses=sum(len(row['training_crossings']) for row in rows),
                                test_crosses=sum(len(row['test_crossings']) for row in rows),
                                training_segments_verified=all(row['status'] == 'VERIFIED' for row in rows))
        test_status = 'HISTORICAL_DATA_VERIFIED' if not missing and all(
            len(m['complete_frequencies']) == len(FREQUENCIES) for m in members) else 'INCOMPLETE_PHYSICAL_INPUT'
        output = _wire(dict(protocol=PLAN, source_walk46=walk.TAPE, fold=number, status=test_status,
                            train_since=train, train_through=first-timedelta(days=1), test_since=first,
                            test_through=through, first_test_session=session, train_days=required[:len(required)-len(test_days)],
                            test_days=test_days, missing_days=missing, totals=totals, members=members))
        folder = OUTPUT / 'folds' / str(number)
        digest = _stored(folder, output)
        universe._atomic(folder / 'receipt.json', universe._bytes(dict(protocol=PLAN, fold=number, sha256=digest)))
        print('fold', number, output['status'], len(output['train_days']), len(output['test_days']), digest,
              {f: v['test_crosses'] for f, v in totals.items()}, flush=True)


def load_fold(number):
    """Verify a single fixed fold manifest and its ordered training/test boundaries."""
    _require(type(number) is int and number in WINDOWS, 'FOLD_SELECTION')
    folder = OUTPUT / 'folds' / str(number)
    receipt = json.loads((folder / 'receipt.json').read_bytes())
    digest = receipt['sha256']
    _require(receipt['protocol'] == PLAN and receipt['fold'] == number and len(digest) == 64 and
             set(digest) <= set('0123456789abcdef'), 'FOLD_RECEIPT')
    fold = _read(folder / (digest + '.json'), digest)
    train, first, end = WINDOWS[number]
    _require(fold['fold'] == number and fold['protocol'] == PLAN and fold['source_walk46'] == walk.TAPE and
             (fold['train_since'], fold['test_since'], fold['test_through']) == (str(train), str(first), str(end)),
             'FOLD_BINDING')
    return fold


def iter_fold_segments(number):
    """Yield physical indicators cropped to the fold end and the frozen test crossover tape."""
    fold = load_fold(number)
    cutoff = fold['test_through']
    for member in fold['members']:
        path = OUTPUT / member['receipt']
        _require(json.loads(path.read_bytes())['sha256'] == member['sha256'], 'FOLD_MEMBER_SHA')
        physical = load_segment(path)
        four = {f: dict(item, bars=[dict(row, fold_phase='LISTING_PREHEAT' if row['phase'] == 'LISTING_PREFIX'
                                       else 'PRE_TRAIN_WARMUP' if row['trading_day'] < fold['train_since']
                                       else 'TRAIN' if row['trading_day'] < fold['test_since'] else 'TEST')
                                    for row in item['bars'] if row['trading_day'] <= cutoff])
                for f, item in physical['frequencies'].items()}
        yield dict(physical, owned_since=member['first_owned'], owned_through=member['last_owned'],
                   fold=number, train_since=fold['train_since'], test_since=fold['test_since'], test_through=cutoff,
                   source_first_owned=member['source_first_owned'], source_last_owned=member['source_last_owned'],
                   rank1_retirement_observed=member['rank1_retirement_observed'],
                   source_last_confirmed_at={f: item['source_last_confirmed_at']
                                             for f, item in member['frequencies'].items()},
                   frequencies=four, crossings={f: item['test_crossings'] for f, item in member['frequencies'].items()},
                   training_crossings={f: item['training_crossings'] for f, item in member['frequencies'].items()})


def prior_rank1_crossings(number, frequency, as_of, *, include_test=False):
    """Yield only this fold’s known rank1 cross pool before a timezone-aware target endpoint."""
    _require(frequency in FREQUENCIES and as_of.utcoffset() is not None, 'TRAINING_SELECTION')
    fold = load_fold(number)
    for member in fold['members']:
        groups = member['frequencies'][frequency]
        options = groups['training_crossings'] + (groups['test_crossings'] if include_test else [])
        yield from (row for row in options if DT(row['confirmed_at']) < as_of)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--folds-only', action='store_true', help='reuse the materialized local market receipts')
    parser.add_argument('--fold', type=int, action='append', choices=tuple(WINDOWS))
    args = parser.parse_args()
    check_plan()
    frozen = _locked_walk()
    if not args.folds_only:
        try:
            with universe.local_market() as market:
                build_segments(market, frozen)
        except OperationalError:
            raise SystemExit('TAPES50_LOCAL_CATALOG_READ_UNAVAILABLE') from None
    build_folds(frozen, args.fold)


if __name__ == '__main__':
    main()
