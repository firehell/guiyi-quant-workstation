"""Attribute already-seen causal geometry by period and compare archived human answers."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json

from scripts.research import subing_adaptive_universe47 as universe


ROOT = universe.ROOT
OUTPUT = universe.OUTPUT.parent.parent / 'subing-adaptive-48/geometry'
PLAN = '0381b1f8d10e0258801c37250df8dd5d7215ad9aef2d2c14f6737f622e90d55f'
UNIVERSE = 'b9734a23084a30a6f119a33586d77524fe82c1912e52eed8821f3366f1c47126'
SOURCES = {
    27: ('output/subing-original-evidence-27/entry/report-v2.json',
         '651c3fd72fb1554ec5be48e7f186475dd77e8dd2454247ff31c1aa0b9c504d35'),
    36: ('output/subing-original-evidence-36/entry/report.json',
         'f04594f9a2ef794bb107ebda8b6da1d667178d0af632f0e7294b8e3d1706aefe'),
    37: ('output/subing-original-evidence-37/entry/report.json',
         '3a7063f57277b0617c2a837fc8ab2969a70c9b6ed227b7d88a36e91cfc337a11'),
    39: ('output/subing-original-evidence-39/short/report.json',
         'fb1003d66a93fc197ef8905a2d34b154be30d9753e3bd78a90779c89e3a4b595'),
}
PRODUCTS = ('jm', 'sa')
FREQS = ('5m', '15m', '30m', '60m')
PAIRS = (('15m', '30m'), ('30m', '60m'), ('60m', '1d'))
MODELS = ('half_median', 'relative04')
D = Decimal


def _require(condition, key):
    if not condition:
        raise ValueError('GEOMETRY48_' + key)


def check_plan():
    raw = (ROOT / 'docs/research/subing-adaptive-geometry48.md').read_bytes()
    plan, marker, _ = raw.partition('\n## 结果\n'.encode())
    _require(marker and sha256(plan).hexdigest() == PLAN, 'PROTOCOL')


def _read(path, digest):
    return universe.coverage._checked(ROOT / path, digest)


def _at(value):
    at = datetime.fromisoformat(value)
    _require(at.utcoffset() is not None, 'TIMEZONE')
    return at.astimezone(timezone.utc).isoformat()


def _key(product, contract, period, day, at, side):
    return product, contract.split('.')[0], period, day, _at(at), side


def _window(trading_day):
    for name, (first, last) in universe.coverage.WINDOWS.items():
        if first <= trading_day <= last:
            return name
    return None


def _written_answers():
    for batch, (path, digest) in SOURCES.items():
        data = _read(path, digest)
        if batch == 27:
            records = ((key, row['facts'], 'SHORT', row['owner_geometry'], None)
                       for key, row in data['shorts']['charts'].items())
        elif batch == 36:
            records = ((key, row['market'], row['group'].split(':')[2], row['human_geometry'], None)
                       for key, row in data['cases'].items())
        elif batch == 37:
            records = ((key, row['market'], 'SHORT', row['original_geometry'], None)
                       for key, row in data['transfer']['cases'].items())
        else:
            records = ((key, row, 'SHORT', row['answers']['near']['human'], row['answers']['near']['status'])
                       for key, row in data['items'].items())
        for name, market, side, geometry, grade in records:
            if geometry not in ('NEAR', 'FAR') or grade not in (None, 'SCORED'):
                continue
            product, freq, day = (market[k] for k in ('product', 'frequency', 'trading_day'))
            if product not in PRODUCTS or freq not in FREQS or _window(day) is None:
                continue
            ident = _key(product, market['contract'], freq, day, market.get('bar_end', market.get('at')), side)
            yield ident, dict(batch=batch, case=name, geometry=geometry, original_height=market.get('height'))


def _scales(cross):
    return dict(absolute=abs(Fraction(cross['height'])),
                price_bps=Fraction(cross['distances']['price'])*10_000 if cross['distances']['price'] else None,
                atr_units=Fraction(cross['distances']['atr20']) if cross['distances']['atr20'] else None)


def _quartiles(values):
    known = sorted(value for value in values if value is not None)
    if not known:
        return dict(n=0, missing=len(values), p25=None, p50=None, p75=None)
    result = dict(n=len(known), missing=len(values)-len(known))
    for pos, q in [('p25', 1), ('p50', 2), ('p75', 3)]:
        index, remainder = divmod((len(known)-1)*q, 4)
        value = known[index]
        if remainder:
            value += Fraction(remainder, 4)*(known[index+1]-value)
        result[pos] = str(value)
    return result


def _agreement(left, right):
    if left == right == 'UNPROVEN':
        return 'BOTH_ABSTAIN'
    if 'UNPROVEN' in (left, right):
        return 'ONE_ABSTAINS'
    if left == right:
        return 'SAME_' + left
    return 'DISAGREE'


def _summarize_values(group):
    return {name: _quartiles([row[name] for row in group])
            for name in ('absolute', 'price_bps', 'atr_units')}


def _market():
    saved = _read('output/subing-adaptive-47/universe/index.json', UNIVERSE)
    _require(saved['protocol'] == universe.PLAN and all(not row['missing'] for row in saved['windows'].values()),
             'UNIVERSE_SCOPE')
    market, endpoints = {}, set()
    owners = defaultdict(list)
    scales, pairs = defaultdict(list), defaultdict(list)
    recorded = 0
    for window, index in saved['windows'].items():
        for source in index['receipts']:
            receipt_path = universe.OUTPUT / source['receipt']
            _require(json.loads(receipt_path.read_bytes())['sha256'] == source['sha256'], 'RECEIPT_DRIFT')
            current = universe.load_segment(receipt_path)
            product, contract = current['product'], current['physical_contract']
            in_cases = product in PRODUCTS
            if in_cases:
                owners[product, contract].append((current['owned_since'], current['owned_through']))
            by_freq = {}
            for f, crosses in current['crossings'].items():
                if in_cases:
                    endpoints.update((product, contract, f, row['trading_day'], _at(row['bar_end']))
                                     for row in current['frequencies'][f]['bars'] if row['phase'] == 'OWNED')
                by_freq[f] = {}
                for row in crosses:
                    _require(_window(row['trading_day']) == window and _at(row['confirmed_at']) > _at(row['bar_end']),
                             'MARKET_CLOCK')
                    identity = _key(product, contract, f, row['trading_day'], row['bar_end'], row['direction'])
                    key = identity[3:]
                    _require(key not in by_freq[f], 'DUPLICATE_CROSS')
                    by_freq[f][key] = row
                    values = _scales(row)
                    sign = 'POSITIVE' if D(row['height']) > 0 else 'NEGATIVE' if D(row['height']) < 0 else 'ZERO'
                    scales[window, product, f, row['direction']].append(dict(values, zero_side=sign))
                    if in_cases:
                        _require(identity not in market, 'DUPLICATE_CASE_CROSS')
                        market[identity] = row
                    recorded += 1
            for low, high in PAIRS:
                common = by_freq[low].keys() & by_freq[high].keys()
                for key in sorted(common):
                    l, h = by_freq[low][key], by_freq[high][key]
                    left, right = _scales(l), _scales(h)
                    ratios = {name: right[name]/value if value and right[name] is not None else None
                              for name, value in left.items()}
                    agreements = {model: _agreement(l[model]['verdict'], h[model]['verdict']) for model in MODELS}
                    pairs[window, product, low, high, key[2]].append(dict(ratios, judgments=agreements))
    _require(recorded == saved['unique_crosses'], 'CROSS_COUNT')
    scale_report = [
        dict(window=w, product=p, frequency=f, direction=side, n=len(rows),
             zero_axis=dict(Counter(row['zero_side'] for row in rows)), scales=_summarize_values(rows))
        for (w, p, f, side), rows in sorted(scales.items())
    ]
    pair_report = [
        dict(window=w, product=p, lower=low, higher=high, direction=side, n=len(rows),
             higher_to_lower=_summarize_values(rows),
             judgments={model: dict(Counter(row['judgments'][model] for row in rows)) for model in MODELS})
        for (w, p, low, high, side), rows in sorted(pairs.items())
    ]
    return recorded, market, endpoints, owners, scale_report, pair_report


def _grade(human, judgment):
    return 'ABSTAIN' if judgment == 'UNPROVEN' else 'MATCH' if human == judgment else 'DISAGREE'


def _case(ident, answers, market, endpoints, owners):
    product, contract, freq, day, at, side = ident
    outcome = dict(product=product, contract=contract, frequency=freq, trading_day=day, at=at,
                   direction=side, sources=answers)
    same_results = {row['geometry'] for row in answers}
    if len(same_results) != 1:
        return dict(outcome, status='CONFLICTING_HUMAN_ANSWERS')
    human, = same_results
    outcome['human'] = human
    if freq not in universe.FREQUENCIES:
        return dict(outcome, status='UNSUPPORTED_FREQUENCY')
    row = market.get(ident)
    if row is None:
        if not any(first <= day <= last for first, last in owners[product, contract]):
            status = 'OUTSIDE_OWNED_CONTRACT_SEGMENT'
        elif ident[:-1] not in endpoints:
            status = 'NO_EXACT_COMPLETED_ENDPOINT'
        elif (*ident[:-1], 'LONG' if side == 'SHORT' else 'SHORT') in market:
            status = 'OPPOSITE_CROSS_DIRECTION'
        else:
            status = 'NO_CROSS_AT_ENDPOINT'
        return dict(outcome, status=status)
    point = D(row['height'])
    precision = D('0.000001')
    old_heights = {D(answer['original_height']).quantize(precision)
                   for answer in answers if answer.get('original_height') is not None}
    if old_heights and old_heights != {point.quantize(precision)}:
        return dict(outcome, status='ORIGINAL_HEIGHT_CONFLICT', canonical_height=str(point),
                    original_heights=sorted(map(str, old_heights)))
    return dict(outcome, status='SCORED', canonical_height=str(point), market_source=row['source'],
                decisions={model: dict(verdict=row[model]['verdict'], grade=_grade(human, row[model]['verdict']),
                                       causal_evidence=row[model])
                           for model in MODELS})


def _counts(cases):
    valid = [row for row in cases if row['status'] == 'SCORED']
    total = len(valid)
    metrics = {}
    for model in MODELS:
        counts = Counter(row['decisions'][model]['grade'] for row in valid)
        n, agreed = counts['MATCH'] + counts['DISAGREE'], counts['MATCH']
        metrics[model] = dict(match=agreed, disagree=counts['DISAGREE'], abstain=counts['ABSTAIN'],
                              all_agreement=str(Fraction(agreed, total)) if total else None,
                              determined_agreement=str(Fraction(agreed, n)) if n else None)
    return dict(unique_cases=len(cases), scored=total, status=dict(Counter(row['status'] for row in cases)), metrics=metrics)


def report():
    check_plan()
    recorded, market, endpoints, owners, scales, pairs = _market()
    answered = defaultdict(list)
    for identity, row in _written_answers():
        answered[identity].append(row)
    cases = [_case(ident, rows, market, endpoints, owners) for ident, rows in sorted(answered.items())]
    groups = {f'{product}:{freq}': _counts([row for row in cases if
                                            (row['product'], row['frequency']) == (product, freq)])
              for product in PRODUCTS for freq in FREQS}
    return dict(schema='subing_adaptive_geometry48_v1', protocol=PLAN, universe_sha256=UNIVERSE, cases=cases,
                total=_counts(cases), groups=groups, descriptive_crosses=recorded, scales=scales,
                matched_periods=pairs, already_answered_source_sha256={str(k): pair[1] for k, pair in SOURCES.items()},
                independent_score=None)


def store(result):
    raw = universe._bytes(result)
    digest = sha256(raw).hexdigest()
    path = OUTPUT / (digest + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        universe._atomic(path, raw)
    _require(path.read_bytes() == raw, 'REPORT_DIGEST')
    return path


if __name__ == '__main__':
    value = report()
    print(store(value))
    print(value['total'])
