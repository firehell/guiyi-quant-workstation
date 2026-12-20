"""Frozen training-only donor scales for the eight opened JM rolling folds."""
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_scale49 as scale
from scripts.research import subing_adaptive_tapes50 as tapes


ROOT = tapes.ROOT
PLAN = '74dbc86b2bb0f3dc25829da3297d0261f60e81f93540d795acb3a7cba040a940'
POLICY = 'subing_adaptive_training51_prior_completed_train_only_atr20_half_median_v1'
FREQUENCY = '15m'
LAST = date(2026, 3, 31)
TICK = timedelta(microseconds=1)
FOLDS = {
    2: '68631d6db7af441e77d88f45075f0c4864648cac0f0da172464325fb926e3dea',
    3: 'ce1f8a9d1cfa0a553fbb1a918066007ceff1f368a71d09f9d54b696aa94edda7',
    4: '30d506e3eec47b449325e02f3f812c060851b3dc4c5bae992f07244d32e4bf51',
    5: 'b4dd08eacbf839e9cc280a2ef4988c1e1cec1d6e98d90d5db7deb6945584ea4e',
    6: '0bd730f673ba8edb39797e43d386ee53d710feed9df260d39d6c5e4b2727f6ac',
    7: '6c7b55e26c4ed0259fe800803a2363e713bbf51bce946e2b8628cab3f76acd57',
    8: '44473b1da78d6c5fc23ae7679c1287fbd72c5d36d5f207abca625d4ddf0c4300',
    9: '691d95763455376454702c58b96516365ca7d34825dbff805d9b670aefbd1547',
}


def _require(ok, reason):
    if not ok:
        raise ValueError('TRAINING51_' + reason)


def check_plan():
    path = ROOT / 'docs/research/subing-adaptive-walk51.md'
    raw = path.read_bytes().split('\n## 结果\n'.encode(), 1)[0]
    _require(sha256(raw).hexdigest() == PLAN, 'PROTOCOL')


@dataclass(frozen=True)
class FoldClock:
    number: int
    train_since: date
    test_since: date
    test_through: date
    first_test_session: datetime
    train_days: frozenset[str]
    test_days: frozenset[str]

    @classmethod
    def read(cls, number, fold):
        _require(type(number) is int and number in range(2, 10), 'FOLD_NUMBER')
        train, first, end = tapes.WINDOWS[number]
        _require(fold['fold'] == number and fold['protocol'] == tapes.PLAN
                 and fold['source_walk46'] == tapes.walk.TAPE and fold['missing_days'] == []
                 and (fold['train_since'], fold['train_through'], fold['test_since'], fold['test_through']) ==
                 (str(train), str(first-timedelta(days=1)), str(first), str(end)) and end <= LAST,
                 'FOLD_SCOPE')
        session = scale._at(fold['first_test_session'])
        training, testing = fold['train_days'], fold['test_days']
        _require(training and testing and
                 all(str(train) <= d < str(first) for d in training) and
                 all(str(first) <= d <= str(end) for d in testing) and
                 sorted(set(training+testing)) == training+testing and
                 session.date() <= date.fromisoformat(testing[0]), 'FOLD_CALENDAR')
        return cls(number, train, first, end, session, frozenset(training), frozenset(testing))


def _point(clock, contract, raw, *, training):
    phase = 'TRAIN' if training else 'TEST'
    point = scale._point(f'fold_{clock.number}', raw)
    _require((point.product, point.frequency, point.contract, raw['fold_phase']) ==
             ('jm', FREQUENCY, contract, phase) and point.known_at == point.at+TICK, 'CROSS_IDENTITY')
    if training:
        _require(point.trading_day in clock.train_days and point.known_at < clock.first_test_session,
                 'DONOR_TRAIN_ONLY')
    else:
        _require(point.trading_day in clock.test_days and point.at >= clock.first_test_session, 'TEST_TARGET_SCOPE')
    return point


def _donor_segment(member, clock, points, load_segment):
    # A segment clipped at the fold end cannot masquerade as already complete.
    # These members end before the start of test even in the materialized fold.
    if member['rank1_retirement_observed'] is not True or member['source_last_owned'] >= str(clock.test_since):
        return None
    path = (tapes.OUTPUT / member['receipt']).resolve()
    _require(path.is_relative_to((tapes.OUTPUT/'segments').resolve()) and path.name == 'receipt.json',
             'DONOR_RECEIPT_PATH')
    receipt = json.loads(path.read_bytes())
    _require(receipt['sha256'] == member['sha256'], 'DONOR_RECEIPT_ID')
    segment = load_segment(path)
    _require(sha256(tapes.universe._bytes(segment)).hexdigest() == member['sha256']
             and segment['product'] == 'jm' and segment['physical_contract'] == member['physical_contract']
             and segment['owned_through'] == member['last_owned']
             and segment['owned_through'] == member['source_last_owned']
             and segment['owned_through'] in clock.train_days, 'DONOR_SEGMENT_ID')
    freq = segment['frequencies'][FREQUENCY]
    tail = freq['bars'][-1] if freq.get('bars') else None
    if freq.get('owned_status') != 'VERIFIED' or tail is None:
        return None
    completion = scale._at(tail['confirmed_at'])
    _require(tail['phase'] == 'OWNED' and tail['quality'] == 'VERIFIED' and tail['completed'] is True
             and tail['trading_day'] == segment['owned_through'] and
             completion == scale._at(tail['bar_end'])+TICK and completion < clock.first_test_session and
             completion == scale._at(member['frequencies'][FREQUENCY]['source_last_confirmed_at']),
             'DONOR_COMPLETION')
    expected = {scale._at(raw['bar_end']): raw for raw in segment['crossings'][FREQUENCY]
                if raw['trading_day'] in clock.train_days}
    owned = {scale._at(row['bar_end']): row['source'] for row in freq['bars']
             if row['phase'] == 'OWNED' and row['quality'] == 'VERIFIED' and row['trading_day'] in clock.train_days}
    _require(len(expected) == len(points), 'DONOR_OWNED_COVERAGE')
    for point in points:
        raw = expected.pop(point.at, None)
        _require(raw is not None and owned.get(point.at) == point.target_source and
                 (point.contract, point.target_source, point.known_at, point.side, point.height,
                                     point.atr20, point.distance) ==
                 (raw['physical_contract'], raw['source'], scale._at(raw['confirmed_at']), raw['direction'],
                  Decimal(raw['height']), Decimal(raw['atr20']) if raw['atr20'] is not None else None,
                  Fraction(raw['distances']['atr20']) if raw['distances']['atr20'] is not None else None),
                 'DONOR_CROSS_IDENTITY')
    return scale.Owner(segment['physical_contract'], segment['owned_through'], completion, points)


def _decide(clock, owners, targets):
    cohort = {}
    decisions = {}
    for target in sorted(targets, key=lambda point: (point.at, point.contract)):
        _require(target.trading_day in clock.test_days and target.at >= clock.first_test_session and
                 (target.product, target.frequency) == ('jm', FREQUENCY), 'TEST_TARGET_SCOPE')
        # Qualifying source segments are frozen once, before any test observation.
        # Maturity can select a subset for a contract but never updates it in test.
        if target.contract not in cohort:
            selected = scale._older_owners(target, owners)
            _require(all(owner.completed_at < clock.first_test_session
                         and all(point.known_at < clock.first_test_session and point.trading_day in clock.train_days
                                 for point in owner.points) for owner in selected), 'TRAIN_REFERENCE_CUTOFF')
            cohort[target.contract] = scale._reference(selected)
        row = scale._judge(target, cohort[target.contract])
        key = target.contract, target.frequency, target.at
        _require(key not in decisions, 'DUPLICATE_TEST_TARGET')
        decisions[key] = _wire(dict(row, policy=POLICY))
    return decisions


def _resolve(number):
    check_plan()
    _require(type(number) is int and number in range(2, 10), 'FOLD_NUMBER')
    fold = tapes.load_fold(number)
    fold_identity = sha256(tapes.universe._bytes(fold)).hexdigest()
    _require(fold_identity == FOLDS[number], 'FOLD_DIGEST')
    clock = FoldClock.read(number, fold)
    members, owners, targets, training = fold['members'], [], [], set()
    for member in members:
        identity, standalone = member['physical_contract'], member['frequencies'][FREQUENCY]
        testing = tuple(_point(clock, identity, row, training=False) for row in standalone['test_crossings'])
        overlaps_test = member['last_owned'] >= str(clock.test_since)
        _require(standalone['status'] == 'VERIFIED' or not overlaps_test, 'TEST_MARKET_INCOMPLETE')
        targets.extend(testing)
        points = tuple(_point(clock, identity, row, training=True) for row in standalone['training_crossings'])
        keys = {(p.contract, p.at) for p in points}
        _require(len(keys) == len(points) and not training.intersection(keys), 'DUPLICATE_TRAIN_POINT')
        training.update(keys)
        if standalone['status'] == 'VERIFIED':
            owner = _donor_segment(member, clock, points, tapes.load_segment)
            if owner is not None:
                owners.append(owner)
    stats = fold['totals'][FREQUENCY]
    _require(len(training) == stats['train_crosses'] and len(targets) == stats['test_crosses']
             and len(targets) > 0, 'FOLD_CROSS_COVERAGE')
    results = _decide(clock, owners, targets)
    summary = _wire(dict(fold=number, policy=POLICY, train_since=clock.train_since, test_since=clock.test_since,
                         test_through=clock.test_through, first_test_session=clock.first_test_session,
                         fold_sha256=fold_identity, test_targets=len(results),
                         train_crosses=len(training), source_segments=[dict(contract=owner.contract,
                             actual_last_rank1_day=owner.last_day, completed_at=owner.completed_at,
                             training_crosses=len(owner.points)) for owner in owners],
                         counts=dict(Counter(row['verdict'] for row in results.values())),
                         usable_reference_count=sum(row['count'] >= scale.MIN_REFERENCES for row in results.values()),
                         training_and_target_sha256=payload_hash(list(results.values()))))
    return results, summary


def verdicts(number):
    """Return 49-shaped test decisions keyed by physical contract, 15m and UTC end."""
    return _resolve(number)[0]


def audit(number):
    """Describe the exact folded input and completed training-only donor segments."""
    return _resolve(number)[1]


if __name__ == '__main__':
    for fold in range(2, 10):
        print(json.dumps(audit(fold), sort_keys=True, ensure_ascii=False), flush=True)
