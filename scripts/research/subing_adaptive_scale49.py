"""A causal cross-month ATR distance comparison over the two frozen development windows."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
import re
from statistics import median

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_geometry48 as answered
from scripts.research import subing_adaptive_universe47 as universe


ROOT = universe.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-49/scale'
PLAN = '256b642b6f1062d4420352952c18908073e151c3562c7b2707fd0e8541a4d2ea'
POLICY = 'subing_adaptive_scale49_prior_completed_earlier_month_atr20_half_median_v1'
HUMAN = '46a5b1dee660adbd3d993ce8f9ba9d851977e772297ca266d86f8a4ec34d71e0'
MIN_REFERENCES = 20
D = Decimal


def _require(condition, label):
    if not condition:
        raise ValueError('SCALE49_' + label)


def _at(value):
    at = value if isinstance(value, datetime) else datetime.fromisoformat(value)
    _require(at.utcoffset() is not None, 'TIMEZONE')
    return at.astimezone(timezone.utc)


def _month(contract):
    match = re.fullmatch(r'[A-Z]+(\d{2})(0[1-9]|1[0-2])', contract)
    _require(match is not None, 'PHYSICAL_CONTRACT_MONTH')
    return tuple(map(int, match.groups()))


def check_plan():
    data = (ROOT / 'docs/research/subing-adaptive-scale49.md').read_bytes()
    protocol, marker, _ = data.partition('\n## 结果\n'.encode())
    _require(marker and sha256(protocol).hexdigest() == PLAN, 'PROTOCOL')


@dataclass(frozen=True)
class Point:
    window: str
    product: str
    frequency: str
    contract: str
    trading_day: str
    at: datetime
    known_at: datetime
    target_source: str
    height: Decimal
    close: Decimal
    atr20: Decimal | None
    distance: Fraction | None
    side: str
    volume_ratio: str | None
    half: str
    half_ratio: str | None


@dataclass(frozen=True)
class Owner:
    contract: str
    last_day: str
    completed_at: datetime | None
    points: tuple[Point, ...]


@dataclass(frozen=True)
class Reference:
    count: int
    completed_segments: int
    excluded_missing_scale: int
    last_reference: datetime | None
    distance: Fraction | None
    source: str
    contracts: tuple[str, ...]


def _point(window, row):
    at, known = _at(row['bar_end']), _at(row['confirmed_at'])
    height, close = D(row['height']), D(row['close'])
    atr = D(row['atr20']) if row['atr20'] is not None else None
    q = row['distances']['atr20']
    _require(at < known and row['source'] and close > 0 and row['direction'] in ('LONG', 'SHORT') and
             row['half_median']['verdict'] in {'NEAR', 'FAR', 'UNPROVEN'}, 'CROSS_IDENTITY')
    distance = Fraction(abs(height))/Fraction(atr) if atr is not None and atr > 0 else None
    _require((Fraction(q) if q is not None else None) == distance, 'ATR_DISTANCE')
    return Point(window, row['product'], row['frequency'], row['physical_contract'], row['trading_day'],
                 at, known, row['source'], height, close, atr, distance, row['direction'], row['volume_ratio'],
                 row['half_median']['verdict'], row['half_median']['ratio'])


def _older_owners(target, owners):
    month = _month(target.contract)
    return tuple(owner for owner in owners if owner.contract != target.contract and _month(owner.contract) < month
                 and owner.completed_at is not None and owner.completed_at < target.at
                 and owner.last_day < target.trading_day)


def _reference(active_owners):
    physical = [row for owner in active_owners for row in owner.points]
    eligible = [row for row in physical if row.distance is not None]
    _require(all(row.known_at <= owner.completed_at and row.trading_day <= owner.last_day
                 for owner in active_owners for row in owner.points), 'DONOR_CLOCK')
    _require(len({(row.contract, row.at) for row in physical}) == len(physical), 'DUPLICATE_DONOR')
    ordered = sorted(eligible, key=lambda row: (row.known_at, row.contract))
    trace = [(row.contract, row.frequency, row.at, row.known_at, row.target_source, str(row.distance)) for row in ordered]
    return Reference(len(ordered), len(active_owners), len(physical)-len(ordered),
                     ordered[-1].known_at if ordered else None,
                     median(row.distance for row in ordered) if ordered else None,
                     payload_hash(trace), tuple(sorted({row.contract for row in ordered})))


def _judge(target, references):
    _require(references.last_reference is None or references.last_reference < target.at, 'STRICT_HISTORY')
    _require(target.contract not in references.contracts, 'TARGET_CONTRACT_LEAK')
    verdict, ratio = 'UNPROVEN', None
    if target.height == 0:
        reason = 'ZERO_TARGET_HEIGHT'
    elif target.distance is None:
        reason = 'TARGET_ATR20_UNPROVEN'
    elif references.count < MIN_REFERENCES:
        reason = 'FEWER_THAN_TWENTY_EARLIER_MONTH_CROSSES'
    elif references.distance == 0:
        reason = 'ZERO_REFERENCE_MEDIAN'
    else:
        ratio = target.distance/references.distance
        if ratio <= Fraction(1, 2):
            verdict, reason = 'NEAR', 'AT_MOST_HALF_EARLIER_MONTH_MEDIAN'
        elif ratio >= 2:
            verdict, reason = 'FAR', 'AT_LEAST_TWICE_EARLIER_MONTH_MEDIAN'
        else:
            reason = 'BETWEEN_HALF_AND_TWICE_EARLIER_MONTH_MEDIAN'
    return dict(window=target.window, product=target.product, contract=target.contract, frequency=target.frequency,
                trading_day=target.trading_day, bar_end=target.at, known_at=target.known_at, direction=target.side,
                target_source=target.target_source, source=references.source, policy=POLICY, verdict=verdict, reason=reason,
                count=references.count, last_reference=references.last_reference,
                reference_contracts=references.contracts, completed_reference_segments=references.completed_segments,
                reference_missing_scale=references.excluded_missing_scale,
                reference_median=str(references.distance) if references.distance is not None else None,
                distance=str(target.distance) if target.distance is not None else None,
                ratio=str(ratio) if ratio is not None else None, atr20=target.atr20, height=target.height,
                close=target.close, volume_ratio=target.volume_ratio, half_verdict=target.half,
                half_ratio=target.half_ratio)


def _load_market():
    frozen = answered._read('output/subing-adaptive-47/universe/index.json', answered.UNIVERSE)
    _require(frozen['protocol'] == universe.PLAN and all(not row['missing'] for row in frozen['windows'].values()),
             'UNIVERSE_SCOPE')
    groups = defaultdict(list)
    for window, index in frozen['windows'].items():
        for receipt in index['receipts']:
            path = universe.OUTPUT / receipt['receipt']
            _require(json.loads(path.read_bytes())['sha256'] == receipt['sha256'], 'RECEIPT_DRIFT')
            segment = universe.load_segment(path)
            for frequency, events in segment['crossings'].items():
                points = tuple(_point(window, row) for row in events)
                product, contract = segment['product'], segment['physical_contract']
                first, last = segment['owned_since'], segment['owned_through']
                _require(all((row.product, row.contract, row.frequency) == (product, contract, frequency)
                             and first <= row.trading_day <= last for row in points), 'OWNER_SEGMENT_IDENTITY')
                technical = segment['frequencies'][frequency]
                tail = technical['bars'][-1] if technical['bars'] else None
                completed = None
                if technical.get('owned_status') == 'VERIFIED' and tail is not None:
                    _require(tail['trading_day'] == last and tail['phase'] == 'OWNED' and tail['completed'],
                             'OWNER_SEGMENT_CLOSE')
                    completed = _at(tail['confirmed_at'])
                groups[product, frequency].append(Owner(contract, last, completed, points))
    _require(sum(len(owner.points) for group in groups.values() for owner in group) == frozen['unique_crosses'],
             'CROSS_COVERAGE')
    return groups


def market_report():
    check_plan()
    entries = []
    grouped = defaultdict(Counter)
    for group in _load_market().values():
        cached = {}
        for target in sorted((point for owner in group for point in owner.points), key=lambda item: item.at):
            active = _older_owners(target, group)
            key = tuple((owner.contract, owner.completed_at) for owner in active)
            if key not in cached:
                cached[key] = _reference(active)
            result = _judge(target, cached[key])
            entries.append(result)
            stats = grouped[target.window, target.product, target.frequency]
            stats[result['verdict']] += 1
            stats['reference_ready'] += result['count'] >= MIN_REFERENCES
            stats['half_' + result['half_verdict']] += 1
            stats['reason_' + result['reason']] += 1
    _require(len({(r['contract'], r['frequency'], r['bar_end']) for r in entries}) == len(entries),
             'DUPLICATE_TARGET')
    summary = [dict(window=window, product=product, frequency=frequency, counts=dict(counts))
               for (window, product, frequency), counts in sorted(grouped.items())]
    return _wire(dict(policy=POLICY, protocol=PLAN, universe_sha256=answered.UNIVERSE,
                      crosses=len(entries), entries=entries, summary=summary))


def _store(value, folder):
    raw = universe._bytes(value)
    digest = sha256(raw).hexdigest()
    path = OUTPUT / folder / (digest + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        universe._atomic(path, raw)
    _require(path.read_bytes() == raw, 'OUTPUT_DIGEST')
    return path


def _market_cache():
    check_plan()
    pointer = OUTPUT / 'verdicts-receipt.json'
    if not pointer.exists():
        return market_report()
    receipt = json.loads(pointer.read_bytes())
    _require(receipt['protocol'] == PLAN and receipt['universe_sha256'] == answered.UNIVERSE
             and re.fullmatch(r'[a-f0-9]{64}', receipt['sha256']), 'VERDICT_RECEIPT')
    path = f'output/subing-adaptive-49/scale/market/{receipt["sha256"]}.json'
    report = answered._read(path, receipt['sha256'])
    _require(report['protocol'] == PLAN and report['universe_sha256'] == answered.UNIVERSE, 'VERDICT_ARCHIVE')
    return report


def verdicts():
    """Return the pre-answer market decisions by (contract, frequency, aware UTC bar_end)."""
    market = _market_cache()
    return {(row['contract'], row['frequency'], _at(row['bar_end'])): row for row in market['entries']}


def scored_report(market, market_sha256):
    # Read already-answered geometry only after the market decision tape is sealed.
    cases = answered._read(f'output/subing-adaptive-48/geometry/{HUMAN}.json', HUMAN)
    _require(cases['universe_sha256'] == market['universe_sha256'], 'ANSWER_ARCHIVE_SCOPE')
    points = {(r['contract'], r['frequency'], _at(r['bar_end'])): r for r in market['entries']}
    scores = []
    for case in cases['cases']:
        if case['status'] != 'SCORED':
            continue
        key = case['contract'], case['frequency'], _at(case['at'])
        row = points[key]
        _require((row['product'], row['trading_day'], row['direction'], row['target_source']) ==
                 (case['product'], case['trading_day'], case['direction'], case['market_source']), 'ANSWER_IDENTITY')
        scores.append(dict(cases=[r['case'] for r in case['sources']], target=row, human=case['human'],
                           grade=answered._grade(case['human'], row['verdict']),
                           half_grade=answered._grade(case['human'], row['half_verdict'])))
    return dict(policy=POLICY, protocol=PLAN, market_sha256=market_sha256, answers_sha256=HUMAN,
                summary=dict(candidate=Counter(row['grade'] for row in scores),
                             half=Counter(row['half_grade'] for row in scores)), cases=scores,
                independent_score=None)


def main():
    market = market_report()
    path = _store(market, 'market')
    receipt = dict(policy=POLICY, protocol=PLAN, universe_sha256=answered.UNIVERSE, sha256=path.stem)
    universe._atomic(OUTPUT / 'verdicts-receipt.json', universe._bytes(receipt))
    scored = scored_report(market, path.stem)
    print(path)
    print(_store(scored, 'scored'))
    print(market['crosses'], scored['summary'])


if __name__ == '__main__':
    main()
