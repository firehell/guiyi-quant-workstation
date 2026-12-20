"""Compare exactly which already-answered volume cases Original's geometry could explain."""
from collections import Counter, defaultdict
from decimal import Decimal as D
from hashlib import sha256
from itertools import combinations

from scripts.research import subing_original_gate71 as gate

ROOT = gate.e.universe.ROOT
OUTPUT = ROOT/'output/subing-original-79/ceiling'
PLAN = 'fca81f57a7e0e892252c1c44ff04ec1a16da2fdba0c674f1d47f285255d142cd'
REVIEW = '8118dc3c300ef10980bf814ea0608f701128016a4d3d8592e45b582198cf1060'
MARKET = '9b1d0257aadadb3aec05761ba17961f2caa3a1de5b4d36e8cbbb6b6c6458ac50'
GEOMETRIES = ('NEAR', 'FAR', 'UNPROVEN')
ERAS = ('original', 'revised')


def check(condition, reason):
    if not condition:
        raise ValueError('CEILING79_' + reason)


def forced(facts, adjacent, opening, lanes):
    result = {}
    for geometry in GEOMETRIES:
        scale = dict(verdict=geometry, reason='DIAGNOSTIC_' + geometry)
        values = gate.lanes(facts, adjacent, opening, scale, lanes)
        result[geometry] = values
    return result


def explicitly_matches(action, answers):
    return (action != 'WAIT_EVIDENCE' and set(answers) == {action})


def constraint(options, item):
    return {geometry for geometry, action in options.items() if explicitly_matches(action, item['answers'])}


def minimum_conflict(allowed):
    """One reproducible smallest witness. Three options require at most three exclusions."""
    for size in range(1, min(len(allowed), len(GEOMETRIES)) + 1):
        for chosen in combinations(allowed, size):
            if not set.intersection(*(allowed[key] for key in chosen)):
                return chosen
    return ()


def held_out(options, allowed, items):
    results = {}
    for key, item in items.items():
        others = [choices for lane, choices in allowed.items() if key != lane]
        feasible = set(options).intersection(*others)
        actions = {options[geometry] for geometry in feasible}
        if not others:
            status = 'NO_OTHER_QUANTITY'
        elif not feasible:
            status = 'CONFLICTING_TRAINING_QUANTITIES'
        elif len(actions) > 1:
            status = 'AMBIGUOUS_ACTION'
        elif actions == {'WAIT_EVIDENCE'}:
            status = 'UNPROVEN_ACTION'
        else:
            status = 'EXACT' if explicitly_matches(next(iter(actions)), item['answers']) else 'DIFFERENT'
        results[key] = dict(status=status, feasible=sorted(feasible), actions=sorted(actions))
    return results


def score(options, items, human):
    allowed = {key: constraint(options, item) for key, item in items.items()}
    wins = {geometry: sum(geometry in values for values in allowed.values()) for geometry in GEOMETRIES}
    maximum = max(wins.values())
    independent = sum(map(bool, allowed.values()))
    chart_actions = Counter(next(iter(set(item['answers']))) for item in items.values()
                            if len(set(item['answers'])) == 1)
    return dict(n=len(items), original=wins['UNPROVEN'], oracle=wins.get(human),
                independent=independent, joint=maximum,
                single_action_unrestricted=max(chart_actions.values(), default=0),
                resolved_by_correct_geometry=wins.get(human, wins['UNPROVEN'])-wins['UNPROVEN'],
                irreducible_singleton=len(items)-independent, additional_shared_loss=independent-maximum,
                maximizers=[k for k in GEOMETRIES if wins[k]==maximum],
                allowed={key: sorted(values) for key, values in allowed.items()},
                minimum_conflict=minimum_conflict(allowed),
                minimum_joint_only_conflict=minimum_conflict({k: v for k, v in allowed.items() if v}),
                held_out=held_out(options, allowed, items))


def merged(lanes, era):
    quantities = defaultdict(lambda: dict(answers=[], lanes=[]))
    for lane in lanes:
        item = quantities[lane['quantity']]
        item['answers'].append(lane[era])
        item['lanes'].append(lane['lane'])
    return {q: item for q, item in sorted(quantities.items())}


def project_case(target, reviewed, known, legacy, catalog, models):
    key = tuple(target['key'])
    facts, adjacent, opening, rank, witnesses = gate.case_inputs(target, catalog, models)
    bar = facts.market
    check(bar.source == reviewed['source'] == known['market']['source']
          and reviewed['names'] == known['cases'] and reviewed['answers'] == known['human']
          and opening.reason == reviewed['range_reason']
          and gate._wire(witnesses) == reviewed['upper']
          and str(bar.trading_day) == key[3] <= '2026-03-31', 'ANSWERED_MARKET_BINDING')
    older = [value for value in legacy if value['case'] in reviewed['names']]
    additional = [('old:' + row['lane'], D(row['lane'])) for row in older if row['lane'] != 'actual']
    fixed = forced(facts, adjacent, opening, additional)
    answers = []
    for lane, quantity in [('actual', bar.volume), ('equal', bar.previous_volume)]:
        item = {era: reviewed['answers'][era][lane] for era in ERAS}
        if item['original'] is not None:
            answers.append(dict(lane=lane, group=lane, quantity=quantity, **item))
    for item in older:
        old_lane = item['lane']
        lane = 'actual' if old_lane == 'actual' else 'old:' + old_lane
        quantity = bar.volume if lane == 'actual' else D(old_lane)
        check(item['decision'] == reviewed['lanes'][lane], 'HISTORICAL_TAPE')
        answers.append(dict(lane='old:' + old_lane, group='legacy', quantity=quantity,
                            original=item['original'], revised=item['revised'], quantity_evidence=item['quantity']))
    baseline = fixed['UNPROVEN']['actual']['original']
    options = {}
    for geometry, lanes in fixed.items():
        options[geometry] = lanes['actual']['median']['action']
        for label, value in lanes.items():
            sealed = reviewed['lanes'][label]
            check(gate._wire(value['original']) == sealed['original'] and
                  gate._wire(value['volume_ratio']) == sealed['volume_ratio']
                  and value['original'] == baseline and value['median']['action'] == options[geometry],
                  'UNCHANGED_MARKET_VOLUME_AND_GATE')
    first = baseline['reason']
    check(rank['verdict'] in GEOMETRIES and options[rank['verdict']] == reviewed['lanes']['actual']['median']['action']
          and options['UNPROVEN'] == baseline['action'], 'ORIGINAL_RANK59_PARITY')
    check(first == gate.GEOMETRY or len(set(options.values())) == 1, 'NON_GEOMETRY_VETO')
    human = known['human_geometry']
    check(human in GEOMETRIES[:2] and human == target['human'], 'HUMAN_GEOMETRY')
    if first != gate.GEOMETRY:
        reason = first
    elif options['NEAR'] == 'WAIT_OPENING_RANGE':
        reason = opening.reason
    else:
        reason = 'ACTION_NOT_EXPRESSED_BY_GEOMETRY'
    return dict(key=key, names=reviewed['names'], human_geometry=human, source=bar.source, known=bar.confirmed_at,
                market=reviewed['market'], upper=witnesses, first=first, range_reason=opening.reason,
                obstruction=reason, geometry_options=options, projection=fixed, lanes=answers,
                answer_sources=reviewed['answer_sources'])


def aggregate(rows, era, group):
    totals, misses, holdout, reviews = Counter(), Counter(), Counter(), Counter()
    result = []
    for row in rows:
        used = row['lanes'] if group == 'union' else [x for x in row['lanes'] if x['group'] == group]
        items = merged(used, era)
        if not items:
            continue
        rated = score(row['geometry_options'], items, row['human_geometry'])
        for name in ('n', 'original', 'oracle', 'independent', 'joint', 'resolved_by_correct_geometry',
                     'single_action_unrestricted', 'irreducible_singleton', 'additional_shared_loss'):
            totals[name] += rated[name]
        totals['charts'] += 1
        totals['charts_all_exact'] += rated['joint'] == rated['n']
        totals['charts_oracle_all_exact'] += rated['oracle'] == rated['n']
        misses[row['obstruction']] += rated['irreducible_singleton']
        misses['INDIVIDUALLY_FEASIBLE_BUT_SHARED_GEOMETRY_CONFLICT'] += rated['additional_shared_loss']
        holdout.update(item['status'] for item in rated['held_out'].values())
        for item in items.values():
            if len(set(item['answers'])) > 1:
                reviews['SAME_QUANTITY_CONTRADICTORY_ANSWERS'] += 1
            human_ok = explicitly_matches(row['geometry_options'][row['human_geometry']], item['answers'])
            original_ok = explicitly_matches(row['geometry_options']['UNPROVEN'], item['answers'])
            reviews['GAIN_WITH_CORRECT_GEOMETRY'] += human_ok and not original_ok
            reviews['LOSS_WITH_CORRECT_GEOMETRY'] += original_ok and not human_ok
        result.append(dict(names=row['names'], key=row['key'], quantities=items, **rated))
    check(sum(misses.values()) == totals['n']-totals['joint']
          and totals['oracle'] <= totals['joint'] <= totals['independent'] <= totals['n'], 'AGGREGATE_ORDER')
    return dict(totals=dict(totals), irreducible=dict(+misses), held_out=dict(holdout), changes=dict(reviews), rows=result)


def study(output=OUTPUT):
    doc = (ROOT/'docs/research/subing-original-ceiling79.md').read_bytes()
    check(sha256(doc.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PROTOCOL')
    read = gate.h.d.read
    provenance = read(gate.OUTPUT, REVIEW)
    geometry = read(gate.rules.v.OUT, gate.rules.SOURCE_61)
    check((provenance['protocol'], provenance['market'], provenance['original62'], provenance['volume61']) ==
          (gate.PLAN, MARKET, gate.ORIGINAL, gate.rules.SOURCE_61), 'SEALED_REVIEW')
    check(geometry['protocol'] == gate.rules.v.PLAN, 'SEALED_GEOMETRY')
    revisions = gate.rules.v.previous._answers()
    targets, _, catalog, _, _ = gate.dec.inputs()
    reviewed = {tuple(x['key']): x for x in provenance['cases']}
    known = {tuple(x['key']): x for x in geometry['rows']}
    legacy = provenance['historical_volume']
    check(len(legacy) == 23 and len(reviewed) == len(known) == len(targets) == 35
          and {tuple(x['key']) for x in targets} == reviewed.keys() == known.keys(), 'REVIEW_SCOPE')
    models, rows = {}, []
    for target in targets:
        key = tuple(target['key'])
        rows.append(project_case(target, reviewed[key], known[key], legacy, catalog, models))
    changes = [(x['names'], lane['lane'], lane['original'], lane['revised'])
               for x in rows for lane in x['lanes'] if lane['original'] != lane['revised']]
    check(len(changes) == 2 and all(
        ('A4' in names and (lane, before, after) == ('old:47713', 'OBSERVE', 'OPEN_LONG'))
        or ('U01' in names and (lane, before, after) == ('actual', 'OPEN_SHORT', 'DO_NOT_OPEN'))
        for names, lane, before, after in changes), 'REVISION_SCOPE')
    groups = ('actual', 'equal', 'legacy', 'union')
    results = {era: {group: aggregate(rows, era, group) for group in groups} for era in ERAS}
    for era in ERAS:
        check(tuple(results[era][group]['totals']['n'] for group in groups[:3]) == (35, 32, 23), 'LANE_COUNTS')
    amendments = {'A23': revisions['A23'], 'A25': revisions['A25'], 'changed': changes,
                  'use': 'RETROSPECTIVE_REVIEW_ONLY'}
    return gate.e.store(output, dict(protocol=PLAN, original=gate.ORIGINAL, review=REVIEW,
                                    market=MARKET, geometry=gate.rules.SOURCE_61, rows=rows,
                                    revisions=amendments, results=results, independent_score=None))


if __name__ == '__main__':
    print(study())
