"""Independently check the sealed review 07 probes without exposing unanswered forecasts."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from html.parser import HTMLParser
import json
import math

from scripts.research import subing_original_transfer17 as frozen


LOCK_SHA256 = '84bee196a2a8262f776bcc7fe4c01bf56a416490724d2e4fe8d74cf7c1e6ac2c'
PAGE_SHA256 = '34dfebc27ec6f87c23a4406f76bff596287a807640bd63393cdf4e7133a33983'
PAGE = frozen.OUT / 'public/review-07.html'
STAGES = {'earlier': 'earlier', 'held_out': 'all_others'}
LEVELS = ('actual', '95', '97', '99', '100')
GEOMETRY = {'近零': 'NEAR', '偏远': 'FAR', '无法判断': None}
ACTION = {'开多': 'OPEN', '观察': 'OBSERVE', '不开': 'DO_NOT_OPEN', '无法判断': None}
TZ = timezone(timedelta(hours=8))


def _dt(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError('CALIBRATION18_NAIVE_TIME')
    return at


def _load():
    data = json.loads(frozen.read(frozen.LOCK, LOCK_SHA256))
    frozen.read(frozen.ROOT / 'docs/research/subing-original-transfer17.md', data['protocol'])
    if data['protocol'] != frozen.PROTOCOL or data['executable'] is not False or data['blind_score'] is not None:
        raise ValueError('CALIBRATION18_LOCK_SCOPE')
    return data


def _physical(facts):
    cross = facts['cross']
    scope = cross['scope']
    return cross['contract'], scope['frequency'], scope['side'], _dt(cross['bar_end'])


def _quantity(value):
    q = Fraction(value)
    if q <= 0 or q.denominator != 1:
        raise ValueError('CALIBRATION18_VOLUME_INTEGER')
    return q.numerator


def _lots(facts):
    prior = _quantity(facts['previous_volume'])
    return {'actual': _quantity(facts['actual_volume']), **{
        p: math.floor(Fraction(prior * int(p), 100) + Fraction(1, 2)) for p in LEVELS[1:]
    }}


def _range(values):
    low = max((value for value, left, _ in values if left), default=None)
    high = min((value for value, left, _ in values if not left), default=None)
    return {'lo': low, 'hi': high, 'charts': sorted({source for _, _, source in values}),
            'at_lo': sorted(source for value, left, source in values if left and value == low),
            'at_hi': sorted(source for value, left, source in values if not left and value == high)}


def _interval(zone, baseline):
    """Integer volume bounds equivalent to inclusive comparisons of exact ratios."""
    left, right = zone['lo'], zone['hi']
    if left is not None and right is not None and left >= right:
        return {'observe_through': None, 'open_from': None, 'unknown_from': 1, 'unknown_through': None,
                'unknown_kind': 'CONFLICT'}
    low = math.floor(left * baseline) if left is not None else None
    high = math.ceil(right * baseline) if right is not None else None
    start, end = (1 if low is None else low + 1), (None if high is None else high - 1)
    return {'observe_through': low, 'open_from': high, 'unknown_from': start if end is None or start <= end else None,
            'unknown_through': end if end is None or start <= end else None,
            'unknown_kind': 'GAP' if left is not None and right is not None else 'NO_SUPPORT'}


def _which(zone, value, left, right):
    lo, hi = zone['lo'], zone['hi']
    if lo is not None and hi is not None and lo >= hi:
        return 'CONFLICT'
    if lo is not None and value <= lo:
        return left
    if hi is not None and value >= hi:
        return right
    return 'GAP' if lo is not None and hi is not None else 'NO_SUPPORT'


def _count_status(interval, qty):
    lo, hi = interval['observe_through'], interval['open_from']
    if lo is not None and qty <= lo:
        return 'OBSERVE'
    if hi is not None and qty >= hi:
        return 'OPEN'
    return interval['unknown_kind']


def _final(geometry, volume):
    if geometry == 'FAR':
        return 'DO_NOT_OPEN'
    if geometry == 'NEAR' and volume in ('OPEN', 'OBSERVE'):
        return volume
    return 'UNCONFIRMED'


def _donors(target, cases, *, earlier):
    key = _physical(target)
    end, known = key[-1], _dt(target['cross']['confirmed_at'])
    return tuple(row for row in cases.values() if _physical(row['factors']) != key and (
        not earlier or _physical(row['factors'])[-1] < end and _dt(row['factors']['cross']['confirmed_at']) < known
    ))


def _evidence(target, donors):
    cross = target['cross']
    h = Fraction(cross['height_points'])
    axes = {}
    for name, relative in (('points', False), ('relative', True)):
        def distance(x, normalize=relative):
            return abs(Fraction(x['height_points'])) / (Fraction(x['close']) if normalize else 1)

        value = distance(cross)
        zone = _range([(distance(row['factors']['cross']), row['near_zero'] == 'NEAR', row['review_identity'])
                       for row in donors if row['near_zero'] and Fraction(row['factors']['cross']['height_points']) * h > 0])
        axes[name] = zone | {'target': value, 'result': _which(zone, value, 'NEAR', 'FAR')}
    votes = []
    if target['regime'] not in ('CONFIRMED_RANGE', 'UNCONFIRMED') and target['daily_background'] != 'UNCONFIRMED':
        for row in donors:
            if row['factors']['regime'] != target['regime']:
                continue
            prior = _quantity(row['factors']['previous_volume'])
            for action in row['actions']:
                if action['action'] not in ('OPEN', 'OBSERVE'):
                    raise ValueError('CALIBRATION18_UNREVIEWED_DONOR_ACTION')
                votes.append((Fraction(_quantity(action['evaluated_volume']), prior),
                              action['action'] == 'OBSERVE', row['review_identity']))
    geo = {row['result'] for row in axes.values()}
    return (next(iter(geo)) if len(geo) == 1 else 'UNRESOLVED'), axes, _range(votes)


def _probe(target, donors):
    geometry, axes, zone = _evidence(target, donors)
    quantities = _lots(target)
    prior = _quantity(target['previous_volume'])
    ratios = {name: Fraction(q, prior) for name, q in quantities.items()}
    interval = _interval(zone, prior)
    scenarios = {}
    for name, qty in quantities.items():
        volume = _count_status(interval, qty)
        if volume != _which(zone, ratios[name], 'OBSERVE', 'OPEN'):
            raise ValueError('CALIBRATION18_RATIO_INTEGER_DISAGREEMENT')
        scenarios[name] = {'volume': volume, 'conditional': _final(geometry, volume)}
    return {'geometry': geometry, 'axes': axes, 'volume': zone, 'quantities': quantities, 'ratios': ratios,
            'donors': sorted(row['review_identity'] for row in donors), 'intent': None, 'scenarios': scenarios}


def _same(rebuilt, frozen_copy):
    if json.loads(frozen.encoded(rebuilt)) != frozen_copy:
        raise ValueError('CALIBRATION18_REPLAY_DRIFT')


class _Controls(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stamp = None
        self.questions = {}
        self.legends = {}
        self.legend = ''
        self.in_legend = False

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if tag == 'article':
            self.stamp = attrs['data-stamp']
        elif tag == 'legend':
            self.legend = ''
            self.in_legend = True
        if tag not in ('input', 'textarea') or 'name' not in attrs:
            return
        if not self.stamp or 'checked' in attrs:
            raise ValueError('CALIBRATION18_NONNEUTRAL_CONTROL')
        question = self.questions.setdefault(attrs['name'], {'stamp': self.stamp, 'options': []})
        if tag == 'input':
            question['options'].append(attrs['value'])
            self.legends[attrs['name']] = self.legend

    def handle_data(self, data):
        if self.in_legend:
            self.legend += data

    def handle_endtag(self, tag):
        if tag == 'article':
            self.stamp = None
        elif tag == 'legend':
            self.in_legend = False


def _rows(data):
    days = {row['factors']['trading_day'] for row in data['cases'].values()}
    if set(data['visible']) != set(data['selected']) or len(data['visible']) != 3:
        raise ValueError('CALIBRATION18_VISIBLE_COUNT')
    for i, (stamp, chart) in enumerate(sorted(data['visible'].items(), key=lambda pair: _dt(pair[0])), 1):
        local, daily = chart['context'], chart['daily_context']
        if len(local) != 28 or len(daily) != 3:
            raise ValueError('CALIBRATION18_CHART_PREFIX_OR_DAY')
        cutoff = _dt(stamp)
        record = data['forecasts'][stamp]
        facts, last, prev = record['facts'], local[-1], local[-2]
        day = facts['trading_day']
        if (day in days or day != last['trading_day']
                or sha256(frozen.encoded(chart)).hexdigest() != record['prefix_sha256']
                or _physical(facts) != ('JM2605', '15m', 'LONG', cutoff)
                or cutoff != _dt(chart['cutoff']) or cutoff != _dt(last['bar_end'])
                or not all(_dt(a['bar_end']) < _dt(b['bar_end']) for a, b in zip(local, local[1:]))
                or not all(row['trading_day'] < day and _dt(row['bar_end']) < cutoff for row in daily)
                or not all(a['trading_day'] < b['trading_day'] for a, b in zip(daily, daily[1:]))
                or _quantity(last['volume']) != _quantity(facts['actual_volume'])
                or _quantity(prev['volume']) != _quantity(facts['previous_volume'])):
            raise ValueError('CALIBRATION18_CHART_PREFIX_OR_DAY')
        days.add(day)
        yield f'J{i}', cutoff.astimezone(TZ).strftime('%Y-%m-%d %H:%M'), record


def _questions(data):
    questions_ = {}
    binding = {}
    expected_legends = {}
    for key, stamp, record in _rows(data):
        names = {f'{key}-交点': ('geometry', GEOMETRY)}
        expected_legends[f'{key}-交点'] = f"金叉交点 {Decimal(record['facts']['cross']['height_points']):+.3f}"
        prior = _quantity(record['facts']['previous_volume'])
        for level, quantity in _lots(record['facts']).items():
            label = '实量' if level == 'actual' else f'{level}%'
            name = f'{key}-{label}-{quantity}手'
            names[name] = level, ACTION
            whole, decimal = divmod(round(Fraction(1000000 * quantity, prior)), 10000)
            expected_legends[name] = f'{label}　{quantity:,} 手 · {whole}.{decimal:04d}%'
        names[f'{key}-备注'] = 'note', {}
        for name, (level, options) in names.items():
            questions_[name] = {'stamp': stamp, 'options': list(options)}
            binding[name] = level, record
    page = _Controls()
    page.feed(frozen.read(PAGE, PAGE_SHA256).decode())
    if list(page.questions.items()) != list(questions_.items()) or page.legends != expected_legends:
        raise ValueError('CALIBRATION18_PUBLIC_QUESTION_DRIFT')
    return questions_, binding


def questions() -> dict[str, dict]:
    """Return public control identities, local times and choices, with no guesses."""
    return _questions(_load())[0]


def _verdict(answer, prediction, *, resolved):
    if answer is None:
        return 'OWNER_UNCERTAIN'
    if prediction not in resolved:
        return 'ABSTAIN'
    return 'AGREE' if answer == prediction else 'DIFFER'


def _compare(answers: Mapping[str, str]) -> dict:
    """Compare authenticated answers supplied by the owner intake, without guessing unanswered cells."""
    data = _load()
    expected, binding = _questions(data)
    if not isinstance(answers, Mapping) or set(answers) - set(expected):
        raise ValueError('CALIBRATION18_UNKNOWN_ANSWER_KEY')
    finalized, notes, counts = {}, {}, {key: {} for key in STAGES}
    for name, meta in expected.items():
        if name not in answers:
            continue
        text = answers[name]
        if not isinstance(text, str) or meta['options'] and text not in meta['options']:
            raise ValueError('CALIBRATION18_INVALID_ANSWER_VALUE')
        level, record = binding[name]
        if level == 'note':
            if text.strip():
                notes[name] = text.strip()
            continue
        options = GEOMETRY if level == 'geometry' else ACTION
        group = level if level in ('geometry', 'actual') else 'volume_counterfactual'
        answer = options[text]
        checks = {}
        facts = record['facts']
        for mode, sealed_key in STAGES.items():
            probes = _probe(facts, _donors(facts, data['cases'], earlier=mode == 'earlier'))
            _same(probes, record[sealed_key])
            prediction = probes['geometry'] if level == 'geometry' else probes['scenarios'][level]['conditional']
            status = _verdict(answer, prediction, resolved=set(options.values()) - {None})
            counts[mode].setdefault(group, Counter())[status] += 1
            checks[mode] = {'status': status}
            if answer is not None:
                checks[mode]['prediction'] = prediction
        finalized[name] = {'stamp': meta['stamp'], 'owner': text, 'kind': group, **checks}
    total = sum(bool(meta['options']) for meta in expected.values())
    return {'lock_sha256': LOCK_SHA256, 'review': '07', 'mode': 'HISTORICAL_CALIBRATION_ONLY', 'question_count': total,
            'answered': len(finalized), 'unanswered': total - len(finalized), 'comparisons': finalized, 'notes': notes,
            'counts': counts, 'blind_score': None, 'rule_updated': False, 'intent': None}


def _legacy_near(target, cases):
    cross = target['cross']
    height, close = (Fraction(cross[name]) for name in ('height_points', 'close'))
    near, far = set(), set()
    for row in _donors(target, cases, earlier=False):
        p = row['factors']['cross']
        source_height, source_close = (Fraction(p[name]) for name in ('height_points', 'close'))
        if height * source_height <= 0:
            continue
        distance, scaled = abs(height), abs(height) * source_close
        anchor, scaled_anchor = abs(source_height), abs(source_height) * close
        key = _physical(row['factors'])
        if row['near_zero'] == 'NEAR' and distance <= anchor and scaled <= scaled_anchor:
            near.add(key)
        if row['near_zero'] == 'FAR' and distance >= anchor and scaled >= scaled_anchor:
            far.add(key)
    return len(near) >= 2 and not far


def _check_selection(data):
    cases = data['cases']
    used = {row['factors']['trading_day'] for row in cases.values()}
    anchors = [(Fraction(row['factors']['cross']['height_points']), row['near_zero']) for row in cases.values()]
    near_negative = min(h for h, label in anchors if h < 0 and label == 'NEAR')
    far_negative = max(h for h, label in anchors if h < 0 and label == 'FAR')
    near_positive = max(h for h, label in anchors if h > 0 and label == 'NEAR')
    choices = {name: [] for name in ('volume', 'negative', 'positive')}
    excluded = 0
    for stamp, record in data['forecasts'].items():
        facts = record['facts']
        day = facts['trading_day']
        if day in used:
            excluded += 1
            continue
        height = Fraction(facts['cross']['height_points'])
        if facts['regime'] == 'SUPPORTIVE_LOCAL_RISING' and _legacy_near(facts, cases):
            distance = abs(Fraction(facts['actual_volume']) / Fraction(facts['previous_volume']) - 1)
            choices['volume'].append(((distance, _dt(stamp)), stamp, day))
        if far_negative < height < near_negative:
            choices['negative'].append(((_dt(stamp),), stamp, day))
        if height > near_positive:
            choices['positive'].append(((-height, _dt(stamp)), stamp, day))
    pick, ordered_groups = {}, {}
    for name, limit in (('volume', 2), ('negative', 1), ('positive', 1)):
        ordered = sorted(choices[name])
        ordered_groups[name] = [stamp for _, stamp, _ in ordered]
        remaining = limit
        for _, stamp, day in ordered:
            if day not in used and remaining:
                used.add(day)
                pick[stamp] = name
                remaining -= 1
    if pick != data['selected'] or ordered_groups != data['groups']:
        raise ValueError('CALIBRATION18_GROUP_AND_DAY_REPLAY')
    return {'known_answer_day_exclusions': excluded, 'eligible_by_group': {key: len(items) for key, items in choices.items()},
            'selected_by_group': dict(Counter(pick.values()))}


def _historical_result(data, mode):
    counts = {name: Counter() for name in ('geometry', 'actual', 'hypothetical', 'volume_only')}
    evidence = {}
    cases = data['cases']
    for name, case in cases.items():
        facts = case['factors']
        prior = _quantity(facts['previous_volume'])
        donors = _donors(facts, cases, earlier=mode == 'earlier')
        result = _probe(facts, donors)
        archived = data[mode]['detail'][name]
        if case['near_zero']:
            check = _verdict(case['near_zero'], result['geometry'], resolved={'NEAR', 'FAR'}).lower()
            result['geometry_check'] = check
            counts['geometry'][check] += 1
        checks = []
        for action in case['actions']:
            ratio = Fraction(_quantity(action['evaluated_volume']), prior)
            volume = _which(result['volume'], ratio, 'OBSERVE', 'OPEN')
            prediction = _final(result['geometry'], volume)
            check = _verdict(action['action'], prediction, resolved={'OPEN', 'OBSERVE', 'DO_NOT_OPEN'}).lower()
            volume_check = _verdict(action['action'], volume, resolved={'OPEN', 'OBSERVE'}).lower()
            counts['hypothetical' if action['counterfactual'] else 'actual'][check] += 1
            counts['volume_only'][volume_check] += 1
            checks.append({'ratio': ratio, 'predicted': prediction, 'volume_only': volume, 'check': check,
                           'volume_check': volume_check})
        _same(result | {'checks': checks}, archived)
        if name == 'A9':
            evidence = {'other_charts': len(donors), 'bounds': result['volume'], 'integer_range': _interval(result['volume'], prior),
                        'tested_scenarios': result['scenarios']}
    _same(counts, data[mode]['counts'])
    return dict(counts), evidence


def _equal_only(cases, mode):
    """Control volume exactly. Try the same daily/local environment on independent charts."""
    def environment(factors):
        return tuple(factors[key] for key in ('regime', 'daily_background', 'local_shape'))

    def equality(row):
        previous = _quantity(row['factors']['previous_volume'])
        return {item['action'] for item in row['actions'] if _quantity(item['evaluated_volume']) == previous}

    counts, comparisons = Counter(), {}
    for name, target in cases.items():
        if not (answer := equality(target)):
            continue
        facts = target['factors']
        donors = _donors(facts, cases, earlier=mode == 'earlier')
        geometry, _, _ = _evidence(facts, donors)
        matched = {row['review_identity']: equality(row) for row in donors
                   if environment(facts) == environment(row['factors']) and equality(row)}
        actions = set.union(set(), *matched.values())
        prediction = next(iter(actions)) if geometry == 'NEAR' and len(matched) >= 2 and len(actions) == 1 else None
        (single_answer,) = answer
        verdict = _verdict(single_answer, prediction, resolved={'OPEN', 'OBSERVE'})
        counts[verdict] += 1
        comparisons[name] = {'verified_action': single_answer, 'proposal': prediction, 'outcome': verdict,
                             'same_environment_donors': len(matched), 'contrary_donor': len(actions) > 1}
    return {'counts': counts, 'old_samples': comparisons}


def _verify_markets(data):
    seen = set()
    sizes = {}
    for sample in ('training', 'development'):
        hashes, rows = frozen.charts(sample)
        _same(hashes, data['inputs'][sample])
        sizes[sample] = len(rows)
        for facts, chart in rows:
            stamp = facts.cross.bar_end.isoformat()
            if stamp in seen:
                raise ValueError('CALIBRATION18_DUPLICATE_MARKET')
            seen.add(stamp)
            record = data['forecasts'][stamp]
            _same(asdict(facts), record['facts'])
            if sha256(frozen.encoded(chart)).hexdigest() != record['prefix_sha256']:
                raise ValueError('CALIBRATION18_MARKET_PREFIX_DRIFT')
    if seen != set(data['forecasts']):
        raise ValueError('CALIBRATION18_MARKET_COVERAGE')
    return sizes


def audit(*, verify_markets: bool = True) -> dict:
    """Rebuild locked computations and return only old labels and aggregate preanswer checks."""
    data = _load()
    public, _ = _questions(data)
    originals = {name: asdict(row) for name, row in frozen.old.prior.training_cases().items()
                 if row.factors.cross.scope == frozen.t.b.SCOPE}
    _same(originals, data['cases'])
    if len({_physical(row['factors']) for row in data['cases'].values()}) != 21:
        raise ValueError('CALIBRATION18_PHYSICAL_SAMPLE_COUNT')
    selection = _check_selection(data)
    for record in data['forecasts'].values():
        facts = record['facts']
        for mode, sealed_key in STAGES.items():
            _same(_probe(facts, _donors(facts, data['cases'], earlier=mode == 'earlier')), record[sealed_key])
    modes = {mode: _historical_result(data, mode) for mode in STAGES}
    a9 = data['cases']['A9']
    if not a9['review_identity'].endswith(':A15') or 'A15' in data['cases']:
        raise ValueError('CALIBRATION18_A9_A15_CHART_IDENTITY')
    prior = _quantity(a9['factors']['previous_volume'])
    lots = _lots(a9['factors'])
    by_quantity = {_quantity(row['evaluated_volume']): row['action'] for row in a9['actions']}
    known = {key: by_quantity[value] for key, value in lots.items()}
    if known != {'actual': 'OPEN', '95': 'OBSERVE', '97': 'OBSERVE', '99': 'OPEN', '100': 'OPEN'}:
        raise ValueError('CALIBRATION18_A9_A15_SCOPE')
    lo, hi = Fraction(lots['97'], prior), Fraction(lots['99'], prior)
    return json.loads(frozen.encoded({
        'lock_sha256': LOCK_SHA256, 'page_sha256': PAGE_SHA256, 'review': '07',
        'question_count': sum(bool(question['options']) for question in public.values()),
        'underlying_chart_count': len(data['visible']), 'verified_market_coverage': _verify_markets(data) if verify_markets else None,
        'selection': selection, 'verified_frozen_probe_pairs': 2 * len(data['forecasts']),
        'historical_checks': {mode: {'counts': value[0], 'A9_A15_excluded_as_one_chart': value[1]} for mode, value in modes.items()},
        'A9_A15_original': {'review_identity': a9['review_identity'], 'physical_charts': 1, 'prior_quantity': prior,
                            'scenario_quantities': lots, 'observed_labels': known, 'integer_gap_in_original_chart': _interval({'lo': lo, 'hi': hi}, prior)},
        'without_quantity_threshold': {
            'equal_volume_controlled': {mode: _equal_only(data['cases'], mode) for mode in STAGES},
            'can_replace_shrinkage_rule': False,
            'reason': 'SAME_A9_A15_CHART_PRICE_CONTEXT_HAS_DIFFERENT_97_AND_99_ACTIONS',
        },
        'clock_scope': 'STRICTLY_EARLIER_MARKET_CHARTS_DO_NOT_IMPLY_LABELS_KNOWN_AT_THE_HISTORICAL_DATE',
        'blind_score': None, 'rule_updated': False, 'intent': None,
    }))


if __name__ == '__main__':
    print(json.dumps(audit(), ensure_ascii=False, indent=2))
