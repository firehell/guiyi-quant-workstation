"""Re-score the fixed answered quantity scenarios under opening-box observation hypotheses."""
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256

from app.market_data.research_inputs import _wire
from scripts.research import subing_original_ceiling79 as old
from scripts.research import subing_original_chain71 as chain
from scripts.research import subing_original_discipline80 as opening

PLAN = '877dab56c798e5f4120b8633afbe7cbb4777d1e3a72ea218e99317ea349bb7b2'
OUTPUT = chain.ROOT/'output/subing-adaptive-81/cases'
CASES79 = '1a71942201500b83fe8ecca5d55fbcd4a6dc76ccb9ffd8a5dc419ba5af64ba5c'
OPENING80 = '0759e986a72fe16150acba2701259896670abd9bd007642ac5c5b493d37600dd'
RANK71 = '65f3d1b0018b6bb4cd1d9ff0bdc3d63f15f9f9024370ef28977658802bbf51cc'
ARMS = ('rank59', 'all', 'shrink')
OPEN = ('OPEN_LONG', 'OPEN_SHORT')
P17 = 'P17_RANGE_EXIT_CONFIRMED'
AT = old.gate.h.rank.transfer._at


def require(ok, reason):
    if not ok:
        raise ValueError('CASES81_' + reason)


def check_plan():
    raw = (chain.ROOT/'docs/research/subing-adaptive-cases81.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PLAN')


def volume_relation(ratio):
    if ratio is None:
        return 'UNPROVEN'
    ratio = Fraction(ratio)
    require(ratio >= 0, 'VOLUME_NEGATIVE')
    return 'SHRINKING' if ratio < 1 else 'EQUAL' if ratio == 1 else 'EXPANDING'


def actions(action, reentry, relation):
    require(relation in ('SHRINKING', 'EQUAL', 'EXPANDING', 'UNPROVEN'), 'VOLUME_RELATION')
    result = dict.fromkeys(ARMS, action)
    if action not in OPEN or not reentry:
        return result
    result['all'] = 'OBSERVE'
    result['shrink'] = {'SHRINKING': 'OBSERVE', 'UNPROVEN': 'WAIT_EVIDENCE'}.get(relation, action)
    return result


def prove_reentry(point, day):
    """Independently check the current close, first exit and last return on the 80 clock."""
    state, box = point['state'], day['opening']
    low, high = D(box['low']), D(box['high'])
    at, known = AT(point['at']), AT(point['clock'])
    require(day['contract'] == point['contract'] and day['day'] == point['day']
            and low <= high and AT(box['at']) <= AT(box['known_at']) <= known and at <= known
            and point['source'], 'BOX_IDENTITY')
    area = opening.area(D(point['close']), low, high)
    require(area == state['area'], 'CLOSE_AREA')
    first, last = state['first_exit'], state['last_return']
    if first:
        require(first['area'] == opening.area(D(first['close']), low, high)
                and first['area'] in opening.OUTSIDE and first['event'] == 'FIRST_EXIT'
                and first['source'] and AT(box['known_at']) < AT(first['at']) <= at
                and AT(first['at']) <= AT(first['known']) <= known, 'FIRST_STRICT_EXIT')
    if last:
        require(first and AT(first['known']) < AT(last['at']) <= at
                and last['source'] and AT(last['at']) <= AT(last['known']) <= known
                and last['event'] in ('RETURN_INTERIOR', 'RETURN_EDGE')
                and last['area'] == opening.area(D(last['close']), low, high)
                and last['area'] not in opening.OUTSIDE, 'STRICT_RETURN')
    reentry = first is not None and area not in opening.OUTSIDE
    require(reentry == (state['phase'] == 'INSIDE_AFTER_RETURN') and (not reentry or last is not None), 'REENTRY_PHASE')
    return reentry


def market():
    """Check the 71 technical projection against the independent 80 opening receipts."""
    base = chain.read(chain.OUTPUT/'signals', RANK71)
    verified = chain.read(opening.OUTPUT, OPENING80)
    original_market = chain.read(old.gate.OUTPUT/'market', old.MARKET)
    require((base['protocol'], base['arm'], base['original'], base['geometry']) ==
            (chain.PLAN, chain.PROBE, chain.original.SEALED, chain.h.rank.POLICY)
            and (verified['protocol'], verified['gate71'], verified['snapshot']) ==
            (opening.PLAN, old.MARKET, original_market['snapshot'])
            and original_market['protocol'] == old.gate.PLAN, 'SOURCE')
    days = {(r['contract'], r['day']): r for r in verified['days']}
    by_source = {r['source']: r for r in verified['rows']}
    original = {r['source']: r for r in original_market['rows']}
    rows, tallies = {}, Counter()
    for signal in base['rows']:
        source = signal['source']
        bar, prior = by_source[source], original[source]
        require(source not in rows and (signal['product'], signal['frequency']) == ('jm', '15m')
                and (bar['contract'], bar['at'], bar['clock'], bar['side'], bar['p17']) ==
                (signal['contract'], signal['at'], signal['confirmed_at'], signal['side'], signal['range_reason'])
                and bar['day'] <= '2026-03-31'
                and bar['rank59'] == prior['lanes']['actual']['median']
                and (signal['action'], signal['before_range'], signal['geometry'], signal['reason']) ==
                tuple(bar['rank59'][k] for k in ('action', 'before', 'geometry', 'reason'))
                and signal['volume_ratio'] == prior['lanes']['actual']['volume_ratio'], 'MARKET_CLOCK_AND_ACTION')
        active = prove_reentry(bar, days[bar['contract'], bar['day']])
        relation = volume_relation(signal['volume_ratio'])
        projected = actions(signal['action'], active, relation)
        if signal['action'] in OPEN:
            require(signal['range_reason'] == P17 and signal['geometry'] == 'NEAR'
                    and signal['aligned'], 'PREEXISTING_ENTRY_GATE')
            tallies[signal['action']] += 1
            if active:
                tallies['QUALIFIED_REENTRY'] += 1
                tallies['QUALIFIED_REENTRY_'+relation] += 1
        rows[source] = dict(signal=signal, day=bar['day'], close=bar['close'], reentry=active, phase=bar['state']['phase'],
                            ratio=signal['volume_ratio'], relation=relation, actions=projected)
    require(rows.keys() == by_source.keys() == original.keys() and len(rows) == 1379
            and len(days) == 783 and tallies['OPEN_LONG']+tallies['OPEN_SHORT'] == 341
            and sum(r['reentry'] for r in rows.values()) == 356, 'COMPLETE_MARKET')
    return dict(protocol=PLAN, rank=RANK71, opening=OPENING80, scale=base['scale'],
                rows=list(rows.values()), counts=dict(tallies))


def answered(tape):
    source = chain.read(old.OUTPUT, CASES79)
    calibration = chain.read(old.gate.rules.v.OUT, old.gate.rules.SOURCE_61)
    awarded = chain.read(old.gate.OUTPUT, old.REVIEW)
    require((source['protocol'], source['market'], source['review'], source['geometry']) ==
            (old.PLAN, old.MARKET, old.REVIEW, old.gate.rules.SOURCE_61)
            and calibration['protocol'] == old.gate.rules.v.PLAN and awarded['protocol'] == old.gate.PLAN, 'CASES_SOURCE')
    rank = {r['signal']['source']: r for r in tape['rows']}
    quantities = {tuple(r['key']): r['market'] for r in calibration['rows']}
    previous = {tuple(r['key']): r for r in awarded['cases']}
    output = []
    for case in source['rows']:
        key = tuple(case['key'])
        history, receipt = quantities[key], previous[key]
        p, k, frequency, day, at, side = key
        scope = (p, frequency) == ('jm', '15m')
        require(case['source'] == history['source'] == receipt['source'] and case['known'] == history['known']
                and case['range_reason'] == receipt['range_reason'] and (case['source'] in rank) == scope, 'ANSWERED_ID')
        opening_row = rank.get(case['source'])
        base = receipt['lanes']['actual']['median']
        if scope:
            signal = opening_row['signal']
            require((signal['contract'], signal['at'], signal['side'], opening_row['day'], signal['confirmed_at'],
                     signal['action'], signal['geometry'], signal['volume_ratio']) ==
                    (k, at, side, day, case['known'], base['action'], base['geometry'],
                     receipt['lanes']['actual']['volume_ratio']), 'CONTINUOUS_ANSWERED_ID')
        reentry = scope and opening_row['reentry']
        old_volume = D(history['previous_volume']) if history['previous_volume'] is not None else None
        actual_volume = D(history['volume'])
        known = case['geometry_options'][case['human_geometry']]
        scenarios = []
        for item in case['lanes']:
            quantity = D(item['quantity'])
            if item['group'] == 'actual':
                require(actual_volume == quantity, 'ACTUAL_VOLUME')
                label = 'actual'
            elif item['group'] == 'equal':
                require(old_volume == quantity, 'EQUAL_VOLUME')
                label = 'equal'
            else:
                label = 'actual' if item['lane'] == 'old:actual' else item['lane']
            ratio = str(Fraction(quantity)/Fraction(old_volume)) if old_volume is not None and old_volume > 0 else None
            require(ratio == receipt['lanes'][label]['volume_ratio'], 'VOLUME_WITNESS')
            relation = volume_relation(ratio)
            projection = actions(base['action'], reentry, relation)
            if scope and item['group'] == 'actual':
                require(projection == opening_row['actions'], 'REAL_MARKET_PARITY')
            scenarios.append(dict(item, quantity=quantity, ratio=ratio, relation=relation, actions=projection,
                                  oracle=actions(known, reentry, relation)))
        output.append(dict(key=key, names=case['names'], source=case['source'], scope=scope, reentry=bool(reentry),
                           phase=opening_row['phase'] if scope else None, prior_volume=old_volume,
                           range_reason=case['range_reason'], geometry=base['geometry'],
                           human_geometry=case['human_geometry'], lanes=scenarios))
    require(len(output) == 35 and sum(r['scope'] for r in output) == 14, 'ANSWERED_COVERAGE')
    return output


def score(rows, era, group, track):
    counts, differences = Counter(), {'all': [], 'shrink': []}
    for row in rows:
        selected = row['lanes'] if group == 'union' else [x for x in row['lanes'] if x['group'] == group]
        units = old.merged(selected, era)
        projected = {x['quantity']: x for x in selected}
        for quantity, constraints in units.items():
            lane = projected[quantity]
            actions_at = lane[track]
            require(all(x[track] == actions_at for x in selected if x['quantity'] == quantity), 'SAME_QUANTITY')
            exact = {arm: old.explicitly_matches(action, constraints['answers']) for arm, action in actions_at.items()}
            counts['n'] += 1
            for arm, action in actions_at.items():
                counts[arm] += exact[arm]
                counts[arm+'_unproven'] += action == 'WAIT_EVIDENCE'
                if arm == 'rank59' or action == actions_at['rank59']:
                    continue
                kind = 'GAIN' if exact[arm] else 'LOSS' if exact['rank59'] else 'CHANGED_NO_MATCH'
                differences[arm].append(dict(names=row['names'], key=row['key'], volume=quantity,
                                             relation=lane['relation'], kind=kind, old=actions_at['rank59'],
                                             new=action, expected=constraints['answers']))
    return dict(counts=dict(counts), differences=differences)


def verify_signals(tape, bundles):
    """Check every supplied account-bound action and immutable physical decision field."""
    require(set(bundles) == {'all', 'shrink'}, 'BUNDLE_NAMES')
    frozen = {AT(row['signal']['at']): row for row in tape['rows']}
    verified = {}
    for name, (rows, scale, pin) in bundles.items():
        require(list(rows) == list(frozen) and scale == tape['scale'], 'BUNDLE_CLOCK')
        for at, value in rows.items():
            source = frozen[at]
            expected = source['actions'][name]
            base = source['signal']
            actual = _wire(value)
            require(set(actual) == set(base)
                    and all(actual[k] == base[k] for k in base if k not in ('action', 'reason', 'evidence'))
                    and actual['action'] == expected,
                    'BUNDLE_PROJECTION')
            if expected == base['action']:
                require(actual == base, 'BUNDLE_UNAFFECTED')
            else:
                require(all(actual[k] and actual[k] != base[k] for k in ('reason', 'evidence')), 'BUNDLE_POLICY')
        verified[name] = pin
    return verified


def study(output=OUTPUT, *, bundles=None):
    check_plan()
    tape = market()
    market_id = chain.store(output/'market', tape).stem
    rows = answered(tape)
    scope = dict(all=rows, jm15=[r for r in rows if r['scope']], jm15_without_a12b=[
        r for r in rows if r['scope'] and 'A12b' not in r['names']], without_a12b=[
        r for r in rows if 'A12b' not in r['names']])
    scores = {track:{name:{era:{group:score(group_rows, era, group, track)
                                for group in ('actual','equal','legacy','union')}
                           for era in old.ERAS} for name, group_rows in scope.items()}
              for track in ('actions','oracle')}
    require(tuple(scores['actions']['all']['original'][g]['counts']['n'] for g in
                  ('actual','equal','legacy','union')) == (35,32,23,80), 'ANSWERED_QUANTITY_COUNTS')
    tension = [dict(names=r['names'], key=r['key'], lane=l['lane'], quantity=l['quantity'])
               for r in rows if r['human_geometry']=='NEAR' and r['range_reason']==P17
               for l in r['lanes'] if l['oracle']['rank59'] in OPEN and l['oracle']['shrink']=='OBSERVE']
    return chain.store(output, dict(protocol=PLAN, market=market_id, cases79=CASES79,
                                    signal_bundles=verify_signals(tape, bundles) if bundles is not None else None,
                                    rows=rows, scores=scores, a23_same_geometry_volume_blocks=tension,
                                    independent_score=None))


if __name__ == '__main__':
    from scripts.research import subing_adaptive_reentry81 as replay

    print(study(bundles={name: replay.bundle(name) for name in ('all', 'shrink')}))
