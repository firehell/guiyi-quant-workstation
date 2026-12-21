"""Audit a causal crossover ratio and its monotone compatibility with reviewed cases."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_excursion65 as excursion
from scripts.research import subing_adaptive_quartile56 as q75
from scripts.research import subing_original_admission87 as admission
from scripts.research import subing_original_anchors86 as anchors


PLAN = '675d9cd1047ae4d601906d45ffa110f6c3c3f293a1efd942a79e4b2cdaf836ab'
POLICY = 'subing_original88_previous_same_direction_closed_excursion_v1'
PRIOR78 = '0140f730d57747f38fd70368149c048df0074da931488ec5462db93a29c8d53b'
AXES = {
    'points': ('points',),
    'relative': ('relative',),
    'excursion': ('ratio',),
    'a24': ('points', 'relative'),
    'points_excursion': ('points', 'ratio'),
    'relative_excursion': ('relative', 'ratio'),
}
AT = anchors.at


def require(condition, reason):
    if not condition:
        raise ValueError('EXCURSION88_' + reason)


def check_plan():
    raw = (anchors.ROOT / 'docs/research/subing-original-excursion88.md').read_bytes()
    prefix, marker, _ = raw.partition('\n## 结果\n'.encode())
    require(marker and sha256(prefix).hexdigest() == PLAN, 'PLAN')


class ExcursionTape(q75.CrossTape):
    """Index only prior same-direction swings from one verified physical tape."""

    def __init__(self, rows, *, contract, frequency):
        bars = tuple(rows)
        super().__init__(bars, contract=contract, frequency=frequency)
        self.positions = {AT(bar['bar_end']): i for i, bar in enumerate(bars)}
        self.bars = bars
        self.swings = {}
        for events in self.crosses.values():
            previous, closing = {}, {}
            previous_event = None
            for event in events:
                at, side = event['at'], event['direction']
                require(previous_event is None or previous_event['known_at'] < at, 'EVENT_CLOCK')
                opposite = 'SHORT' if side == 'LONG' else 'LONG'
                left, right = previous.get(side), closing.get(side)
                if left is None:
                    result = dict(reason='NO_PREVIOUS_SAME_DIRECTION', wave=None, ratio=None)
                elif right is None:
                    result = dict(reason='NO_COMPLETED_OPPOSITE_AFTER_LATEST_SAME', wave=None, ratio=None)
                else:
                    a, b = self.positions[left['at']], self.positions[right['at']]
                    require(left['direction'] == side and right['direction'] == opposite
                            and left['at'] <= left['known_at'] < right['at'] <= right['known_at'] < at
                            and a < b < self.positions[at], 'CLOSED_WAVE_CLOCK')
                    span = bars[a:b+1]
                    wave = excursion._interval(left, right, span)
                    wave.update(start_direction=side, end_direction=opposite, completed_bars=len(span))
                    ratio = abs(Fraction(event['height']))/Fraction(wave['peak']) if wave['peak'] > 0 else None
                    result = dict(reason='VERIFIED' if ratio is not None else 'ZERO_PEAK', wave=wave,
                                  ratio=str(ratio) if ratio is not None else None)
                self.swings[at] = result
                previous[side], closing[side] = event, None
                if opposite in previous and closing[opposite] is None:
                    closing[opposite] = event
                previous_event = event

    def evaluate(self, cross, *, as_of=None):
        at, known = AT(cross['bar_end']), AT(cross['confirmed_at'])
        require((cross['physical_contract'], cross['frequency']) == (self.contract, self.frequency)
                and at <= known and cross['direction'] in ('LONG', 'SHORT') and cross['source'], 'TARGET_IDENTITY')
        target = self.targets.get(at)
        height = Decimal(str(cross['height']))
        require(height.is_finite(), 'TARGET_HEIGHT')
        info = dict(reason='TARGET_CROSS_UNPROVEN', wave=None, ratio=None)
        previous_source = None
        if as_of is not None and AT(as_of) < known:
            info['reason'] = 'TARGET_NOT_YET_CONFIRMED'
        elif target:
            _, event = target
            if (event['known_at'], event['direction'], event['source'], event['height']) == (
                    known, cross['direction'], cross['source'], height):
                previous_source = event['previous_source']
                info = self.swings[at].copy()
            else:
                info['reason'] = 'TARGET_SOURCE_OR_HEIGHT_MISMATCH'
        result = dict(policy=POLICY, contract=self.contract, frequency=self.frequency, at=at, known_at=known,
                      direction=cross['direction'], target_source=cross['source'], previous_source=previous_source,
                      height=height, **info)
        return dict(result, source=payload_hash(result))

    def prefix(self, cross, projection):
        end = self.positions[AT(cross['bar_end'])]
        prefix = ExcursionTape(self.bars[:end+1], contract=self.contract, frequency=self.frequency)
        require(prefix.evaluate(cross) == projection, 'PREFIX')


@dataclass(frozen=True, slots=True)
class Sample:
    identity: str
    month: str
    group: tuple
    label: str
    points: Fraction
    relative: Fraction
    ratio: Fraction | None


def _coordinates(sample, dimensions):
    points = tuple(getattr(sample, name) for name in dimensions)
    return None if None in points else points


def _leq(left, right):
    return all(a <= b for a, b in zip(left, right, strict=True))


def _conflicts(group):
    near = [(s.identity, coords) for s, coords in group if s.label == 'NEAR']
    far = [(s.identity, coords) for s, coords in group if s.label == 'FAR']
    return {n: tuple(f for f, fc in far if _leq(fc, nc)) for n, nc in near}


def _maximum_matching(conflicts):
    """Maximum disjoint incompatible pairs equals minimum labels that must be dropped."""
    matched = {}

    def augment(near, seen):
        for far in conflicts[near]:
            if far in seen:
                continue
            seen.add(far)
            if far not in matched or augment(matched[far], seen):
                matched[far] = near
                return True
        return False

    for near in sorted(conflicts):
        augment(near, set())
    return tuple(sorted((near, far) for far, near in matched.items()))


def _leave_month(sample, coords, group):
    donors = [(s, values) for s, values in group if s.month != sample.month]
    classes = {s.label for s, _ in donors}
    if coords is None:
        return dict(reason='TARGET_UNPROVEN', verdict=None, classes=sorted(classes))
    if len(classes) < 2:
        return dict(reason='DONOR_CLASS_UNPROVEN', verdict=None, classes=sorted(classes))
    if any(_conflicts(donors).values()):
        return dict(reason='DONOR_CONFLICT', verdict=None, classes=sorted(classes))
    near = [s.identity for s, values in donors if s.label == 'NEAR' and _leq(coords, values)]
    far = [s.identity for s, values in donors if s.label == 'FAR' and _leq(values, coords)]
    require(not (near and far), 'LEAVE_MONTH_MONOTONE')
    label = 'NEAR' if near else 'FAR' if far else None
    return dict(reason='FORCED' if label else 'SENSITIVE', verdict=label,
                near=near, far=far, classes=sorted(classes))


def score(samples, dimensions):
    """Report a bound with no fitted decision threshold and isolation by physical month."""
    require(len({s.identity for s in samples}) == len(samples), 'DUPLICATE_LABEL')
    groups = defaultdict(list)
    for s in samples:
        coords = _coordinates(s, dimensions)
        if coords is not None:
            groups[s.group].append((s, coords))
    conflicts, mandatory_losses = [], []
    for group in groups.values():
        pairs = _conflicts(group)
        conflicts.extend((n, f) for n, fs in pairs.items() for f in fs)
        mandatory_losses.extend(_maximum_matching(pairs))
    leave_month = {s.identity: _leave_month(s, _coordinates(s, dimensions), groups[s.group]) for s in samples}
    assignments = {s.identity: s.label for s in samples}
    scored = sum(map(len, groups.values()))
    return dict(scored=scored, resolved_ceiling=scored-len(mandatory_losses), conflicts=sorted(conflicts),
                disjoint_conflicts=sorted(mandatory_losses), leave_month=leave_month,
                reasons=Counter(v['reason'] for v in leave_month.values()),
                leave_matches=sum(v['verdict'] == assignments[k] for k, v in leave_month.items()),
                leave_errors=sum(v['verdict'] is not None and v['verdict'] != assignments[k]
                                 for k, v in leave_month.items()))


def market(prepared):
    """Measure the full fixed 1,379 JM15 stream without touching reviewed answers."""
    execution, physical, _ = prepared
    scope = admission.SCOPE
    ownership = scope._coverage(prepared)
    require(payload_hash({key: part.identity for key, part in physical.items()}) == scope.PHYSICAL, 'ARCHIVES')
    results, checked = {}, 0
    for contract, segment in physical.items():
        scope._rows(segment, contract, ownership)
        raw = {AT(c['bar_end']): c for c in segment.item['crossings']['15m']}
        tape = ExcursionTape(segment.data['15m'], contract=contract, frequency='15m')
        verified = sorted(scope._targets(segment))
        for index, (stamp, bar, side) in enumerate(verified):
            key = contract, '15m', stamp
            cross = raw[stamp]
            row = tape.evaluate(cross, as_of=AT(cross['confirmed_at']))
            require(key not in results and row['target_source'] == bar['source'] and row['direction'] == side
                    and row['previous_source'] and execution.rank1_by_day[admission.DAY(bar['trading_day'])] == contract,
                    'MARKET_IDENTITY')
            if index in (0, len(verified)//2, len(verified)-1):
                tape.prefix(cross, row)
                checked += 1
            results[key] = row
    require(len(results) == 1379, 'FIXED_COVERAGE')
    return results, checked


def comparison(rows):
    prior = anchors.ROOT / ('output/subing-adaptive-78/swing/market/'+PRIOR78+'.json')
    previous = json.loads(anchors.checked(prior, PRIOR78))['rows']
    require(len(previous) == len(rows), 'PREVIOUS_COVERAGE')
    changes = []
    for old in previous:
        contract, freq, stamp = old['key']
        new = rows[contract, freq, AT(stamp)]
        ref = old['scale']
        require((ref['target_source'], ref['direction'], AT(ref['known_at'])) ==
                (new['target_source'], new['direction'], new['known_at']), 'PREVIOUS_IDENTITY')
        old_wave, new_wave = ref['wave'], new['wave']
        old_span = (old_wave['start_source'], ref['closing_cross_source'], old_wave['peak_source']) if old_wave else None
        new_span = (new_wave['start_source'], new_wave['end_source'], new_wave['peak_source']) if new_wave else None
        if (old_span, ref['ratio']) != (new_span, new['ratio']):
            changes.append(dict(contract=contract, at=stamp, existing=ref['ratio'], current=new['ratio'],
                                existing_witness=old_span, current_witness=new_span, reason=new['reason']))
    return changes


def reviewed():
    pin = admission.LIBRARY
    manifest = anchors.read(pin)
    library = {r.anchor.identity: r for r in anchors.load(pin)}
    raw = {}
    for record in manifest['rows']:
        market = record['market']
        raw[record['case']] = (market['product'], market['contract'], market['frequency'], market['trading_day'],
                               AT(market['bar_end']).isoformat(), record['side'])
    require(len(raw) == len(library) == 30 and set(raw) == library.keys(), 'REVIEW_SCOPE')
    catalog = q75.transfer._features_catalog(raw.values())
    cache, samples, details = {}, [], {}
    for record in manifest['rows']:
        identity = record['case']
        review = library[identity]
        a = review.anchor
        source = a.market
        key = raw[identity]
        digest = record['market_sha256']
        member = (*key[:3], digest)
        if member not in cache:
            bars, = (bars for pin, bars in catalog[key[:3]] if pin == digest)
            cache[member] = ExcursionTape(bars, contract=source.contract, frequency=source.frequency)
        tape = cache[member]
        cross = dict(physical_contract=source.contract, frequency=source.frequency, bar_end=source.bar_end,
                     confirmed_at=source.confirmed_at, direction=a.side, source=source.source, height=source.height)
        proof = tape.evaluate(cross)
        require(proof['previous_source'] == source.previous_source, 'REVIEW_PHYSICAL_SOURCE')
        tape.prefix(cross, proof)
        ratio = Fraction(proof['ratio']) if proof['ratio'] is not None else None
        points = abs(Fraction(source.height))
        samples.append(Sample(identity, source.contract.split('.')[0],
                              (source.product, source.frequency, a.side, source.height > 0),
                              a.geometry, points, points/Fraction(source.close), ratio))
        details[identity] = dict(proof, review=a.geometry, close=source.close, answer_source=review.answer_source)
        if identity == 'A33':
            epoch, _ = tape.targets[source.bar_end]
            candidates = [event for event in tape.crosses[epoch] if event['known_at'] < source.bar_end]
            top = max(candidates, key=lambda item: abs(item['height']))
            require('70' in record['answer']['answer'], 'A33_WITNESS')
            details[identity]['largest_prior_cross'] = top
    return samples, details


def study(prepared=None):
    check_plan()
    rows, prefixes = market(prepared if prepared is not None else admission.chain.h.prepare(market_only=True))
    receipt = payload_hash([rows[key] for key in sorted(rows)])
    prior_conflicts = comparison(rows)
    samples, proofs = reviewed()
    whole = {name: score(samples, dimensions) for name, dimensions in AXES.items()}
    jm15 = [s for s in samples if s.group[:2] == ('jm', '15m')]
    return dict(protocol=PLAN, policy=POLICY, library=admission.LIBRARY, market=receipt,
                market_count=len(rows), market_prefixes=prefixes,
                market_reasons=dict(Counter(r['reason'] for r in rows.values())), prior78=PRIOR78,
                prior78_differences=prior_conflicts, reviewed=proofs, scores=whole,
                jm15={name: score(jm15, dimensions) for name, dimensions in AXES.items()})


if __name__ == '__main__':
    print(json.dumps(_wire(study()), ensure_ascii=False, sort_keys=True))
