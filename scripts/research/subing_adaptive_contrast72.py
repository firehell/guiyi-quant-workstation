"""Causal two-cluster absolute-deviation separation of physical crossover heights."""
from bisect import bisect_left, bisect_right
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from itertools import accumulate
from math import lcm

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_visible70 as visible
from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_original_gate71 as gate

PLAN = '9d8fded67265c9c78a07c535a948b188340a31ecb593794976c113879543d2da'
ARM = 'candidate_contrast72'
POLICY = 'subing_adaptive72_physical_prior_l1_two_clusters_v1'
MINIMUM = 20
OUTPUT = chain.ROOT/'output/subing-adaptive-72/contrast'
VISIBLE = '8ff4b289d0afedad90aea39a06f10c26540a7c90686e33e40b15826342347ffb'
GATE_MARKET = '9b1d0257aadadb3aec05761ba17961f2caa3a1de5b4d36e8cbbb6b6c6458ac50'
GATE_REVIEW = '8118dc3c300ef10980bf814ea0608f701128016a4d3d8592e45b582198cf1060'
q75 = gate.h.rank.q75
e = gate.e


def require(ok, reason):
    if not ok:
        raise ValueError('CONTRAST72_' + reason)


def unproven(reason):
    return dict(verdict='UNPROVEN', reason='CONTRAST72_'+reason, scale=None, ratio=None,
                lower_cutoff=None, upper_cutoff=None, optimal_splits=0, absolute_loss=None)


def classify(height, prior):
    """Exact L1 split. Sorted integer prefix sums give a linear sweep after sorting."""
    if len(prior) < MINIMUM:
        return unproven('FEWER_THAN_20_PRIOR_CROSSES')
    fractions = sorted(abs(Fraction(x)) for x in prior)
    denominator = lcm(*(x.denominator for x in fractions))
    values = [x.numerator*(denominator//x.denominator) for x in fractions]
    totals = list(accumulate(values, initial=0))

    def absolute_loss(start, stop):
        mid = (start+stop)//2
        middle = values[mid]
        low = middle*(mid-start) - (totals[mid]-totals[start])
        high = (totals[stop]-totals[mid]) - middle*(stop-mid)
        return low+high

    losses = [(absolute_loss(0, cut)+absolute_loss(cut, len(values)), values[cut-1]+values[cut])
              for cut in range(2, len(values)-1) if values[cut-1] < values[cut]]
    if not losses:
        return unproven('NO_DISTINCT_TWO_CLUSTER_SPLIT')
    loss = min(x for x, _ in losses)
    centers = [x for cost, x in losses if cost == loss]
    lower, upper = Fraction(centers[0], 2*denominator), Fraction(centers[-1], 2*denominator)
    target = abs(Fraction(height))
    verdict, reason = (('NEAR', 'AT_OR_BELOW_ALL_OPTIMAL_CUTOFFS') if target <= lower else
                       ('FAR', 'ABOVE_ALL_OPTIMAL_CUTOFFS') if target > upper else
                       ('UNPROVEN', 'OPTIMAL_CUTOFFS_DISAGREE'))
    return dict(verdict=verdict, reason='CONTRAST72_'+reason, scale=str(lower) if lower == upper else None,
                ratio=str(target/lower) if lower == upper else None, lower_cutoff=str(lower),
                upper_cutoff=str(upper), optimal_splits=len(centers), absolute_loss=str(Fraction(loss, denominator)))


class ContrastTape(q75.CrossTape):
    """Use the existing physical crossover identity and same-continuity clock."""
    def evaluate(self, cross, *, as_of=None):
        base = super().evaluate(cross, as_of=as_of)
        at = base['bar_end']
        prior = []
        height = base['height']
        if base['previous_source'] is None:
            decision = unproven(base['reason'].removeprefix('QUARTILE56_'))
        else:
            part, event = self.targets[at]
            height = event['height']
            prior = self.crosses[part][:bisect_left(self.ends[part], at)]
            require(all(p['at'] <= p['known_at'] < at for p in prior), 'REFERENCE_CLOCK')
            decision = classify(height, [p['height'] for p in prior])
        result = {k: base[k] for k in ('contract', 'frequency', 'bar_end', 'known_at', 'direction',
                                     'target_source', 'previous_source')}
        result.update(decision, policy=POLICY, height=height, count=len(prior),
                      last_reference=prior[-1]['known_at'] if prior else None)
        result['source'] = payload_hash(result)
        return result


def check_plan():
    raw = (chain.ROOT/'docs/research/subing-adaptive-contrast72.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PLAN')


def candidate_lanes(lanes):
    return {k: dict({name: x for name, x in v.items() if name != 'median'}, contrast=v['median'])
            for k, v in lanes.items()}


def scan(prepared, output=OUTPUT):
    """Build and seal both market-only evidence and the exactly bound 71-format signal stream."""
    check_plan()
    ex, physical, _ = prepared
    expected = gate.separation.validation._coverage(prepared)
    require(payload_hash({k:t.identity for k,t in physical.items()}) == gate.separation.validation.PHYSICAL,
            'PHYSICAL_ARCHIVES')
    details, rows, scales = {}, {}, {}
    for contract, part in physical.items():
        gate.separation.validation._rows(part, contract, expected)
        validator = {at: (raw, side) for at,raw,side in gate.separation.validation._targets(part)}
        tape = e.Tape(part.item)
        model = ContrastTape(tape.rows['15m'], contract=contract, frequency='15m')
        crosses = part.item['crossings']['15m']
        clips = {0, len(crosses)//2, len(crosses)-1}
        for index,cross in enumerate(crosses):
            at = e.AT(cross['bar_end'])
            raw, side = validator[at]
            require(at not in rows and raw['source']==cross['source'] and cross['direction']==side
                    and ex.rank1_by_day[e.DAY(raw['trading_day'])]==contract, 'SIGNAL_IDENTITY')
            scale = model.evaluate(cross)
            if index in clips:
                stop = bisect_right(tape.ends['15m'], at)
                clipped = ContrastTape(tape.rows['15m'][:stop], contract=contract, frequency='15m')
                require(scale == clipped.evaluate(cross), 'CONTRACT_PREFIX')
            facts, adjacent, opening, witness = gate.inputs(tape, cross)
            require((facts, adjacent, opening, witness) == gate.inputs(gate.cropped(tape, cross), cross),
                    'DIRECTION_RANGE_PREFIX')
            finding = gate.lanes(facts, adjacent, opening, scale)
            candidate = gate.h.w.f.apply_rules(tape.judge(cross), cross, scale=scale)
            chain.bind_gate(chain.original.original(tape, at), candidate, cross['trading_day'])
            require((candidate['action'], candidate['reason'], candidate['before_range']) == tuple(
                finding['actual']['median'][k] for k in ('action', 'reason', 'before')), 'CANDIDATE_APPLICATION')
            rows[at] = candidate
            scales[contract,'15m',at] = scale
            details[at] = dict(key=(contract, '15m', at), scale=scale, lanes=candidate_lanes(finding),
                               range_reason=opening.reason, source=raw['source'])
    ordered = dict(sorted(rows.items()))
    require(len(ordered)==1379, 'COVERAGE')
    scale_hash = payload_hash([scales[k] for k in sorted(scales)])
    identity = e.store(output/'signals', dict(protocol=PLAN, arm=ARM, original=chain.original.SEALED,
                      geometry=POLICY, scale=scale_hash, rows=list(ordered.values()))).stem
    market = e.store(output/'market', dict(protocol=PLAN, original=chain.original.SEALED, signals=identity,
                    scale=scale_hash, snapshot=ex.sources, rows=[details[t] for t in ordered])).stem
    return (ordered, scale_hash, identity), market


def signals(prepared):
    """The 71 Chain bundle of ordered rows, scale hash, and signals receipt."""
    return scan(prepared)[0]


def compare_history(market):
    prior = chain.read(gate.OUTPUT/'market', GATE_MARKET)
    require(prior['protocol'] == gate.PLAN and prior['snapshot'] == market['snapshot']
            and len(prior['rows']) == len(market['rows']), 'GATE71_MARKET')
    action, geometry, edges, candidate = Counter(), Counter(), [], {}
    for old, new in zip(prior['rows'], market['rows'], strict=True):
        key = tuple(new['key'])
        require(key==(old['contract'], '15m', old['at']) and old['source']==new['source']
                and new['range_reason']==old['range_reason'] and key not in candidate
                and new['lanes']['actual']['original']==old['lanes']['actual']['original'], 'GATE71_PAIR')
        before, after = old['lanes']['actual']['median'], new['lanes']['actual']['contrast']
        side = new['scale']['direction']
        height = Fraction(new['scale']['height'])
        axis = 'POS' if height > 0 else 'NEG' if height < 0 else 'ZERO'
        action[side, before['action'], after['action']] += 1
        geometry[side, axis, before['geometry'], after['geometry']] += 1
        candidate[key] = new
        if before['action'] != after['action']:
            edges.append(dict(key=key, side=side, source=new['source'], range_reason=new['range_reason'],
                              original_gate=new['lanes']['actual']['original']['reason'],
                              rank59=before, contrast=after))
    return candidate, dict(actions=[(*k, n) for k,n in sorted(action.items())],
                           geometry=[(*k, n) for k,n in sorted(geometry.items())], changes=edges)


def geometry_review(market):
    frozen = chain.read(visible.OUTPUT, VISIBLE)
    require(frozen['protocol'] == visible.PLAN and len(frozen['rows']) == 27, 'VISIBLE70_COHORT')
    rows, scores = [], Counter()
    for known in frozen['rows']:
        key = known['contract'], '15m', known['key'][4]
        observed = market[key]['scale']
        require(known['direction']==observed['direction'] and
                known['visible']['target']['source']==observed['target_source']
                and known['visible']['target']['known_at']==observed['known_at'], 'VISIBLE70_TARGET')
        row = dict(name=known['name'], key=key, side=known['direction'], axis=known['sign'],
                   human=known['human'], scale=observed, baselines={'rank59': known['rank59']})
        scores[known['human'], observed['verdict']] += 1
        rows.append(row)
    return dict(rows=rows, counts=[(*k, n) for k,n in sorted(scores.items())])


def action_review(market):
    previous = chain.read(gate.OUTPUT, GATE_REVIEW)
    require(previous['protocol'] == gate.PLAN and previous['market'] == GATE_MARKET, 'GATE71_ACTIONS')
    targets, _, catalog, _, _ = gate.dec.inputs()
    old = {tuple(x['key']): x for x in previous['cases']}
    historical = previous['historical_volume']
    models, estimators, rows, legacy = {}, {}, [], []
    for target in targets:
        key = tuple(target['key'])
        old_row = old[key]
        p, c, f, _, stamp, side = key
        digest = target['market_sha256']
        facts, adjacent, opening, rank, _ = gate.case_inputs(target, catalog, models)
        m = facts.market
        ident = p,c,f,digest
        tape = models[ident][0]
        if ident not in estimators:
            estimators[ident] = ContrastTape(tape.rows[f], contract=c, frequency=f)
        cross = dict(bar_end=stamp, confirmed_at=m.confirmed_at.isoformat(), physical_contract=c,
                     frequency=f, source=m.source, direction=side, height=m.height)
        scale = estimators[ident].evaluate(cross)
        prefix = tape.rows[f][:bisect_right(tape.ends[f], e.AT(stamp))]
        require(scale == ContrastTape(prefix, contract=c, frequency=f).evaluate(cross), 'ANSWERED_PREFIX')
        volume_cases = [(entry, 'old:'+entry['lane']) for entry in historical if entry['case'] in old_row['names']]
        additional = [(lane, gate.D(entry['lane'])) for entry,lane in volume_cases if entry['lane']!='actual']
        projected = candidate_lanes(gate.lanes(facts, adjacent, opening, scale, additional))
        for lane in ('actual', 'equal'):
            require(projected[lane]['original']==old_row['lanes'][lane]['original']
                    and projected[lane]['volume_ratio']==old_row['lanes'][lane]['volume_ratio'], 'ANSWERED_COMMON_GATES')
        if old_row['history60_source']:
            same = market[c, f, stamp]
            require(same['scale'] == _wire(scale) and same['source']==m.source
                    and all(same['lanes'][lane] == _wire(projected[lane]) for lane in ('actual', 'equal')),
                    'ANSWERED_JM15_CONTINUOUS_PARITY')
        rows.append(dict(key=key, names=old_row['names'], source=m.source, range_reason=opening.reason, scale=scale,
                         lanes=projected, answers=old_row['answers'], rank59=rank['verdict']))
        for entry, lane in volume_cases:
            result = projected['actual' if entry['lane']=='actual' else lane]
            legacy.append(dict(case=entry['case'], lane=entry['lane'], contrast=result['contrast'],
                               original=entry['original'], revised=entry['revised'], quantity=entry['quantity']))
    require(len(rows)==35 and sum(x['answers']['original']['equal'] is not None for x in rows)==32 and len(legacy)==23,
            'ANSWERED_COHORT')
    scores = {
        f'{era}/{lane}': Counter(gate.grade(row['lanes'][lane]['contrast']['action'], row['answers'][era][lane])
                                 for row in rows if row['answers'][era][lane] is not None)
        for era in ('original', 'revised') for lane in ('actual', 'equal')}
    scores['23_lanes'] = {era:Counter(gate.grade(row['contrast']['action'], row[era]) for row in legacy)
                          for era in ('original', 'revised')}
    return dict(scores=scores, rows=rows, legacy=legacy)


def review(market_sha, output=OUTPUT):
    sealed = chain.read(output/'market', market_sha)
    require(sealed['protocol'] == PLAN and sealed['original'] == chain.original.SEALED, 'MARKET_SEAL')
    candidate, transitions = compare_history(sealed)
    return e.store(output, dict(protocol=PLAN, market=market_sha, signal=sealed['signals'], scale=sealed['scale'],
                                geometry=geometry_review(candidate), actions=action_review(candidate),
                                transitions=transitions, independent_score=None))


def study(output=OUTPUT):
    _, market = scan(gate.h.prepare(market_only=True), output)
    return review(market, output)


if __name__ == '__main__':
    print(study())
