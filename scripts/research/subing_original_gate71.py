"""Audit Original entry gates and the rank59 substitution on identical completed market inputs."""
from bisect import bisect_left, bisect_right
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256
from statistics import median

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_decisions59 as dec
from scripts.research import subing_adaptive_rules62 as rules
from scripts.research import subing_original_separation62 as separation

h, e = separation.h, separation.e
archive = dec.a.archive
PLAN = '06c945b899205655b91f8e47ed4746b2c8927b35b8679c22324d2d0eeab89108'
ORIGINAL = '4a040118c3262f63850fb32470e591c379fe140b6ad95de55241f9f1cbf05544'
OUTPUT = e.universe.ROOT/'output/subing-original-71/gate'
ADJACENT_REPORT = 'b3033bc1ea867418e556d2a5dff1996b26c8409862932adc1fd3e56db4e3344b'
UPPER = {'15m': ('30m', '60m'), '30m': ('60m',), '60m': ('1d',)}
GEOMETRY = dec.GEOMETRY


def check(ok, reason):
    if not ok:
        raise ValueError('GATE71_' + reason)


def inputs(tape, cross):
    freq, side = cross['frequency'], cross['direction']
    at, known = e.AT(cross['bar_end']), e.AT(cross['confirmed_at'])
    previous, current = tape.pair(freq, at)
    check((tape.product, tape.contract) == (cross['product'], cross['physical_contract'])
          and side in ('LONG', 'SHORT') and current['phase'] == 'OWNED'
          and all(current[k] == cross[k] for k in ('source', 'bar_end', 'confirmed_at', 'trading_day'))
          and e.AT(previous['confirmed_at']) < at <= known, 'CROSS_SOURCE')
    market = e.entry.ShortFacts(tape.product, tape.contract, freq, e.DAY(current['trading_day']),
        at, known, e.AT(previous['bar_end']), e.AT(previous['confirmed_at']), current['source'],
        previous['source'], D(cross['height']), D(current['close']), D(current['ema']),
        D(previous['ema']), 'UNKNOWN', D(current['volume']), D(previous['volume']))
    higher, witnesses, adjacent = [], {}, None
    for upper in UPPER[freq]:
        pair = tape.pair(upper, at, earlier=True)
        if not pair:
            continue
        a, b = pair
        fact = e.PeriodFact(tape.product, tape.contract, upper, e.AT(b['bar_end']), e.AT(b['confirmed_at']),
                            b['source'], None, 'EMA_SIDE')
        check(e.AT(a['confirmed_at']) < fact.bar_end <= fact.confirmed_at < at, 'UPPER_CLOCK')
        prior = e.PriorAverage(fact, D(b['ema']) - D(a['ema']), D(b['close']) - D(b['ema']))
        if upper == UPPER[freq][0]:
            adjacent = e.entry.AdjacentAverage(fact.bar_end, prior)
        higher.append(prior)
        witnesses[upper] = dict(source=b['source'], previous=a['source'], end=fact.bar_end,
                                known=fact.confirmed_at, slope=prior.slope, close_minus_average=prior.close_minus_average)
    return e.entry.EntryFacts(market, side, 'EMA21', tuple(higher)), adjacent, tape.opening(cross), witnesses


def cropped(tape, cross):
    """Keep exactly the opening prefix and the adjacent pairs visible at this signal."""
    at, freq = e.AT(cross['bar_end']), cross['frequency']
    streams = {}
    for f in {'15m', freq, *UPPER[freq]}:
        ends = tape.ends[f]
        stop = bisect_right(ends, at) if f in {'15m', freq} else bisect_left(ends, at)
        start = max(0, stop - 2)
        if f == '15m':
            opening = tape.days[cross['trading_day']]
            if opening:
                start = min(start, bisect_left(ends, e.AT(opening[0]['bar_end'])))
        streams[f] = dict(bars=tape.rows[f][start:stop])
    return e.Tape(dict(product=tape.product, physical_contract=tape.contract, frequencies=streams))


def compare(facts, adjacent, opening, scale, volume=None):
    """The market-scale arm can intervene only at the geometry decision."""
    core = e.entry.evaluate_entry(facts, (), as_of=facts.market.confirmed_at,
                                  adjacent=adjacent, hypothetical_volume=volume)
    check(core.intent is None and core.geometry == 'UNPROVEN' and core.counterfactual == (volume is not None),
          'ORIGINAL_NO_INTENT')
    before, reason = core.action, core.reason
    if reason == GEOMETRY:
        check(core.action == 'WAIT_EVIDENCE' and facts.market.slope is not None
              and facts.market.slope * (1 if facts.side == 'LONG' else -1) > 0, 'GEOMETRY_ENTRY')
        before = {'NEAR': 'OPEN_' + facts.side, 'FAR': 'DO_NOT_OPEN', 'UNPROVEN': 'WAIT_EVIDENCE'}[scale['verdict']]
        reason = scale['reason']
    return dict(original=dict(before=core.action, action=e.opening.qualify_entry(core.action, opening),
                              reason=core.reason, geometry=core.geometry),
                median=dict(before=before, action=e.opening.qualify_entry(before, opening),
                            reason=reason, geometry=scale['verdict']),
                volume_ratio=core.volume_ratio, hypothetical=core.counterfactual)


def lanes(facts, adjacent, opening, scale, additional=()):
    market = facts.market
    results = {k: compare(facts, adjacent, opening, scale, volume) for k, volume in
               [('actual', None), ('equal', market.previous_volume), *additional]}
    actual = results['actual']
    check(all((x['original'], x['median']) == (actual['original'], actual['median'])
              for x in results.values()), 'VOLUME_CHANGED_GATE')
    return results


def verify_scale(model, cross, scale):
    at = e.AT(cross['bar_end'])
    epoch, target = model.targets[at]
    check(target['source'] == scale['target_source'] == cross['source']
          and target['height'] == scale['height'] and target['known_at'] == scale['known_at'], 'SCALE_IDENTITY')
    prior = [r for r in model.crosses[epoch] if r['at'] < at]
    check(all(r['known_at'] < at for r in prior), 'SCALE_CLOCK')
    values = [abs(Fraction(r['height'])) for r in prior]
    center = median(values) if len(values) >= h.rank.MINIMUM else None
    ratio = str(abs(Fraction(target['height'])) / center) if center else None
    verdict = 'UNPROVEN' if ratio is None else 'NEAR' if Fraction(ratio) <= 1 else 'FAR'
    check((scale['count'], scale['last_reference'], scale['ratio'], scale['verdict']) ==
          (len(prior), prior[-1]['known_at'] if prior else None, ratio, verdict), 'SCALE_PREFIX')


def scan(prepared):
    execution, physical, seam = prepared
    coverage = separation.validation._coverage(prepared)
    check(payload_hash({k:t.identity for k,t in physical.items()}) == separation.validation.PHYSICAL, 'ARCHIVES')
    records, adapted, scales = {}, {}, {}
    for contract, source in physical.items():
        separation.validation._rows(source, contract, coverage)
        tape = e.Tape(source.item)
        model = h.rank.RankTape(tape.rows['15m'], contract=contract, frequency='15m')
        crosses = {e.AT(x['bar_end']): x for x in source.item['crossings']['15m']}
        for at, bar, direction in separation.validation._targets(source):
            cross = crosses[at]
            facts, adjacent, opening, witnesses = inputs(tape, cross)
            check((facts, adjacent, opening, witnesses) == inputs(cropped(tape, cross), cross), 'POINT_PREFIX')
            scale = model.evaluate(cross)
            verify_scale(model, cross, scale)
            actual = lanes(facts, adjacent, opening, scale)
            a = actual['actual']
            applied = h.w.f.apply_rules(tape.judge(cross), cross, scale=scale)
            check((applied['action'], applied['before_range'], applied['reason'], applied['geometry'],
                   applied['range_reason'], applied['range_exit']) ==
                  (a['median']['action'], a['median']['before'], a['median']['reason'], a['median']['geometry'],
                   opening.reason, opening.first_exit_at), 'HISTORY60_TECHNICAL_PATH')
            check(at not in records and (applied['source'], applied['side']) == (bar['source'], direction),
                  'SIGNAL_IDENTITY')
            market = facts.market
            records[at] = dict(at=at, known=market.confirmed_at, source=market.source, contract=contract,
                               side=direction, day=str(market.trading_day), height=market.height, slope=market.slope,
                               volume=market.volume, previous_volume=market.previous_volume, upper=witnesses,
                               range_reason=opening.reason, range_exit=opening.first_exit_at, lanes=actual,
                               scale={k: scale[k] for k in ('source', 'count', 'ratio', 'scale', 'last_reference')})
            adapted[at], scales[contract, '15m', at] = applied, scale
    check(len(records) == 1379 and sum(t < seam for t in records) == 573, 'SCOPE')
    return dict(protocol=PLAN, snapshot=execution.sources, original_policy=e.entry.POLICY,
                opening_policy=e.opening.POLICY, median_policy=h.rank.POLICY, archives=separation.validation.PHYSICAL,
                signals=payload_hash([adapted[t] for t in sorted(adapted)]),
                scale=payload_hash([scales[k] for k in sorted(scales)]),
                rows=[records[t] for t in sorted(records)])


def verify_history(market):
    """Compare to the already audited historical signal identities, without running accounts."""
    original = h.d.read(separation.OUTPUT, ORIGINAL)
    check(original['snapshot'] == market['snapshot'] and original['archives'] == market['archives']
          and len(original['rows']) == len(market['rows']), 'ORIGINAL_ARCHIVE')
    for left, right in zip(original['rows'], market['rows'], strict=True):
        actual = right['lanes']['actual']['original']
        higher = [[f, x['end'], x['slope'], x['close_minus_average']] for f, x in right['upper'].items()]
        check(all(left[k] == right[k] for k in ('at', 'source', 'contract', 'side', 'day', 'range_reason', 'range_exit'))
              and left['confirmed_at'] == right['known'] and left['higher'] == higher
              and (left['action'], left['reason'], left['equal_volume_check']) ==
              (actual['action'], actual['reason'], right['lanes']['equal']['original']['before']), 'ORIGINAL_SIGNALS')
    summary = h.d.read(h.OUTPUT, h.SUMMARY)
    check(summary['protocol'] == h.PLAN and summary['terms'] == market['snapshot']['snapshot'], 'HISTORY60_SUMMARY')
    pins = {x['cost']: x['account'] for x in summary['groups'] if x['arm'] == 'rank59'}
    check(set(pins) == set(h.w.f.PROFILES), 'HISTORY60_COSTS')
    for pin in pins.values():
        receipt = h.d.read(h.OUTPUT/'accounts', pin)
        check(receipt['signals'] == market['signals'] == payload_hash(receipt['signal_decisions'])
              and receipt['scale'] == market['scale'], 'HISTORY60_SIGNAL_OR_SCALE')
    return pins


def case_inputs(target, catalog, models):
    p, c, f, _, stamp, side = target['key']
    identity = target['market_sha256']
    model_key = (p, c, f, identity)
    if model_key not in models:
        streams = {}
        for period in {'15m', f, *UPPER[f]}:
            bars, = (rows for digest, rows in catalog[p, c, period] if digest == identity)
            streams[period] = dict(bars=bars)
        tape = e.Tape(dict(product=p, physical_contract=c, frequencies=streams))
        models[model_key] = tape, h.rank.RankTape(tape.rows[f], contract=c, frequency=f)
    tape, model = models[model_key]
    at = e.AT(stamp)
    _, event = model.targets[at]
    _, current = tape.pair(f, at)
    check(event['direction'] == side and event['source'] == current['source'] == target['view']['target_source'],
          'CASE_PHYSICAL_IDENTITY')
    cross = dict(current, product=p, physical_contract=c, frequency=f, direction=side, height=event['height'])
    facts, adjacent, opening, witnesses = proof = inputs(tape, cross)
    check(proof == inputs(cropped(tape, cross), cross), 'CASE_PREFIX')
    scale = model.evaluate(cross)
    verify_scale(model, cross, scale)
    check(all(_wire(scale[k]) == target['view'][k] for k in
              ('source', 'verdict', 'target_source', 'previous_source', 'last_reference', 'count', 'ratio')),
          'CASE_FROZEN_SCALE')
    return facts, adjacent, opening, scale, witnesses


def grade(action, answer):
    if action == 'WAIT_EVIDENCE':
        return 'UNPROVEN'
    if action == answer:
        return 'EXACT'
    if dec.a.action_class(action) == dec.a.action_class(answer):
        return 'SAME_CATEGORY'
    return 'DIFFERENT'


def read_answered(market):
    reference = h.d.read(rules.v.OUT, rules.SOURCE_61)
    adjacent_ref = h.d.read(rules.v.previous.OUTPUT, ADJACENT_REPORT)
    check(reference['protocol'] == rules.v.PLAN and reference['source60'] == ADJACENT_REPORT
          and adjacent_ref['protocol'] == rules.v.previous.PLAN, 'ANSWERED_REFERENCE')
    targets, _, catalog, _, _ = dec.inputs()
    old = {tuple(x['key']): x for x in reference['rows']}
    precomputed = {(x['contract'], x['at'], x['side']): x for x in market['rows']}
    historical = reference['historical_volume']['lanes']
    check(len(targets) == len(old) == 35 and len(historical) == 23, 'ANSWERED_COUNT')
    models, cases, legacy = {}, [], []
    for target in targets:
        key = tuple(target['key'])
        past = old[key]
        facts, adjacent, opening, scale, upper = case_inputs(target, catalog, models)
        m = facts.market
        check((m.source, m.previous_source, m.volume, m.previous_volume, m.slope) ==
              (past['market']['source'], past['market']['previous_source'], D(past['market']['volume']),
               D(past['market']['previous_volume']), D(past['market']['slope'])), 'ANSWERED_INPUTS')
        frozen = [(item, 'old:'+item['lane']) for item in historical if item['case'] in past['cases']]
        alternate = [(lane, D(item['lane'])) for item, lane in frozen if item['lane'] != 'actual']
        actual = lanes(facts, adjacent, opening, scale, alternate)
        main = None
        if key[:1] == ('jm',) and key[2] == '15m':
            joined = precomputed[key[1], key[4], key[-1]]
            check(joined['source'] == m.source and joined['range_reason'] == opening.reason
                  and joined['lanes'] == _wire({k: actual[k] for k in ('actual', 'equal')}), 'CONTINUOUS_CASE_PARITY')
            main = joined['source']
        check(actual['actual']['median']['action'] == past['rank59']['action']
              and opening.reason == past['facts']['range_reason'], 'ANSWERED_RANK59_ACTION')
        cases.append(dict(key=key, names=past['cases'], source=m.source, market=target['market_sha256'],
                          history60_source=main, upper=upper, range_reason=opening.reason, lanes=actual,
                          answers=past['human'], answer_sources=past['raw_provenance'],
                          adjacent60_display_action=past['adjacent60']['action']))
        for item, lane in frozen:
            result = actual['actual' if item['lane'] == 'actual' else lane]
            check(item['original_early'] == item['original_revised'] or
                  (item['case'], item['lane'], item['original_early'], item['original_revised']) ==
                  ('A4', '47713', 'OBSERVE', 'OPEN_LONG'), 'A23_AMENDMENT')
            legacy.append(dict(case=item['case'], quantity=item['volume'], lane=item['lane'], decision=result,
                               original=item['original_early'], revised=item['original_revised']))
    check(sum(x['history60_source'] is not None for x in cases) == 14
          and sum(x['answers']['original']['equal'] is not None for x in cases) == 32
          and sum(x['original'] != x['revised'] for x in legacy) == 1, 'ANSWERED_SCOPE')
    return cases, legacy


def summarize(market, cases, legacy):
    gates = Counter()
    for row in market['rows']:
        actual = row['lanes']['actual']
        original, median = actual['original'], actual['median']
        gates[(row['side'], original['reason'], row['range_reason'], median['action'])] += 1
    scores = {}
    for cohort, rows in (('all', cases), ('jm15', [x for x in cases if x['history60_source']])):
        scores[cohort] = {
            f'{arm}/{era}/{lane}': Counter(grade(row['lanes'][lane][arm]['action'], row['answers'][era][lane])
                                           for row in rows if row['answers'][era][lane] is not None)
            for arm in ('original', 'median') for era in ('original', 'revised') for lane in ('actual', 'equal')}
    scores['23_lanes'] = {f'{arm}/{era}': Counter(grade(row['decision'][arm]['action'], row[era]) for row in legacy)
                          for arm in ('original', 'median') for era in ('original', 'revised')}
    return dict(gates=[(*key, count) for key, count in sorted(gates.items())], scores=scores,
                adjacent60_display_changes=[x['names'] for x in cases
                    if x['adjacent60_display_action'] != x['lanes']['actual']['median']['action']])


def study(output=OUTPUT):
    doc = (e.universe.ROOT/'docs/research/subing-original-gate71.md').read_bytes()
    check(sha256(doc.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PROTOCOL')
    market_file = e.store(output/'market', scan(h.prepare(market_only=True)))
    market = h.d.read(market_file.parent, market_file.stem)
    history = verify_history(market)
    cases, legacy = read_answered(market)
    return e.store(output, dict(protocol=PLAN, market=market_file.stem, original62=ORIGINAL,
                                history60=history, volume61=rules.SOURCE_61, cases=cases, historical_volume=legacy,
                                report=summarize(market, cases, legacy), independent_score=None))


if __name__ == '__main__':
    print(study())
