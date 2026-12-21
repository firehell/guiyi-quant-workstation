"""Fixed all-prefix empirical 75th percentile for physical-contract crossovers."""
from bisect import bisect_right, insort
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_box61 as coverage
from scripts.research import subing_adaptive_decisions59 as decisions
from scripts.research import subing_adaptive_history60 as historical
from scripts.research import subing_adaptive_quartile56 as q75
from scripts.research import subing_adaptive_rank59 as rank

PLAN = '259c517675280dd685eb13f63aa6d1cf10c83f44e2a207acaa7a5107c483e080'
POLICY = 'subing_adaptive63_physical_all_crosses_nearest_rank75_v1'
OUTPUT = rank.OUTPUT.parent.parent / 'subing-adaptive-63/percentile'
MINIMUM = 20
ROOT = historical.base.entry.universe.ROOT
VOLUME = 'aa87927137beee02e8dfacddbbf55965d51750d58a42288ef2dd2648e07a14ce'


def require(valid, key):
    if not valid:
        raise ValueError('PERCENTILE63_' + key)


def _scale(ordered):
    if len(ordered) >= MINIMUM:
        return ordered[(3 * len(ordered) - 1) // 4]
    return None


def _classify(height, scale):
    if scale is None:
        return 'UNPROVEN', 'FEWER_THAN_20_PRIOR_CROSSES', None
    if abs(height) <= scale:
        return 'NEAR', 'AT_OR_BELOW_NEAREST_RANK75', scale
    return 'FAR', 'ABOVE_NEAREST_RANK75', scale


def classify(height, history):
    """Return (verdict, reason, scale) for a finite target and all preceding heights."""
    values = list(history)
    require(height.is_finite() and all(x.is_finite() for x in values), 'HEIGHT')
    return _classify(height, _scale(sorted(map(abs, values))))


class PercentileTape(q75.CrossTape):
    """Bind a 49/51 shaped verdict to the completed physical crossover evidence."""

    def __init__(self, rows, *, contract, frequency):
        super().__init__(rows, contract=contract, frequency=frequency)
        self.prefix = {}
        for events in self.crosses.values():
            values = []
            last_reference, chain = None, None
            for event in events:
                at = event['at']
                require(last_reference is None or last_reference < at, 'REFERENCE_CLOCK')
                self.prefix[at] = dict(count=len(values), scale=_scale(values),
                    first_reference_at=events[0]['at'] if values else None,
                    last_reference=last_reference, references_sha256=chain)
                insort(values, abs(event['height']))
                last_reference = event['known_at']
                chain = payload_hash((POLICY, chain, event))

    def evaluate(self, cross, *, as_of=None):
        binding = super().evaluate(cross, as_of=as_of)
        at = binding['bar_end']
        is_bound = binding['previous_source'] is not None
        if is_bound:
            prefix = self.prefix[at]
            require(prefix['last_reference'] == binding['last_reference'], 'REFERENCE_CLOCK')
            height = self.targets[at][1]['height']
            verdict, reason, scale = _classify(height, prefix['scale'])
        else:
            prefix = dict(count=0, scale=None, first_reference_at=None, last_reference=None, references_sha256=None)
            height = binding['height']
            verdict, reason, scale = 'UNPROVEN', binding['reason'].removeprefix('QUARTILE56_'), None
        result = {key: binding[key] for key in ('contract', 'frequency', 'bar_end', 'known_at', 'direction',
                                                'target_source', 'previous_source')}
        result.update(prefix, verdict=verdict, reason='PERCENTILE63_' + reason, policy=POLICY, height=height,
                      ratio=str(Fraction(abs(height)) / Fraction(scale)) if scale else None)
        result['source'] = payload_hash(result)
        return result


def _check_plan():
    raw = (ROOT / 'docs/research/subing-adaptive-percentile63.md').read_bytes()
    require(sha256(raw.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PROTOCOL')


def _summarize(rows):
    return dict(count=len(rows), p17=Counter(x['technical']['range_reason'] for x in rows),
                geometry=Counter(x['scale']['verdict'] for x in rows),
                rank_geometry=Counter(x['rank_geometry'] for x in rows),
                action=Counter(x['technical']['action'] for x in rows),
                rank_action=Counter(x['rank_action'] for x in rows),
                transition=Counter(x['rank_action'] + '/' + x['technical']['action'] for x in rows),
                geometry_transition=Counter(x['rank_geometry'] + '/' + x['scale']['verdict'] for x in rows),
                newly_open_p17_blocked=sum(x['technical']['action']=='WAIT_OPENING_RANGE' and
                                           not x['rank_before_range'].startswith('OPEN_') for x in rows))


def market(prepared):
    """Create the technical cross tape without reading any labels or account artifacts."""
    expected = coverage._coverage(prepared)
    execution, physical, seam = prepared
    entry, factorial = historical.base.entry, historical.w.f
    archives = payload_hash({key: tape.identity for key, tape in physical.items()})
    require(archives == coverage.PHYSICAL, 'PHYSICAL')
    rows, cuts = {}, []
    for contract, physical_tape in physical.items():
        coverage._rows(physical_tape, contract, expected)
        owned = {at for at, _, _ in coverage._targets(physical_tape)}
        tape = entry.Tape(physical_tape.item)
        data = tape.rows['15m']
        model = PercentileTape(data, contract=contract, frequency='15m')
        baseline = rank.RankTape(data, contract=contract, frequency='15m')
        crosses = physical_tape.item['crossings']['15m']
        require(len(owned) == len(crosses) and owned == {entry.AT(c['bar_end']) for c in crosses}, 'CROSS_SCOPE')
        cut_samples = {0, len(crosses)//2, len(crosses)-1}
        for index, cross in enumerate(crosses):
            ref = tape.judge(cross)
            at = ref['at']
            decision = model.evaluate(cross)
            previous = baseline.evaluate(cross)
            new, old = (factorial.apply_rules(ref, cross, scale=scale) for scale in (decision, previous))
            require(at not in rows and decision['previous_source'] is not None and
                    decision['count'] == previous['count'] and not
                    (old['action'].startswith('OPEN_') and old['action'] != new['action']), 'ACTION_PARITY')
            if index in cut_samples:
                prefix = data[:bisect_right(tape.ends['15m'], at)]
                require(decision == PercentileTape(prefix, contract=contract, frequency='15m').evaluate(cross),
                        'CROPPED_PREFIX')
                cuts.append(at)
            rows[at] = dict(scale=decision, technical=new, rank_geometry=previous['verdict'],
                            rank_action=old['action'], rank_before_range=old['before_range'],
                            day=cross['trading_day'])
    ordered = [rows[at] for at in sorted(rows)]
    require(len(ordered) == 1379 and sum(at < seam for at in rows) == 573 and
            sum(x['rank_action'].startswith('OPEN_') for x in ordered) == 341, 'MARKET_SCOPE')
    return dict(protocol=PLAN, policy=POLICY, snapshot=execution.sources, archives=archives,
                signal_hash=payload_hash([x['technical'] for x in ordered]),
                scale_hash=payload_hash([rows[at]['scale'] for at in sorted(rows, key=lambda t:(rows[t]['scale']['contract'],t))]),
                cuts=sorted(cuts), summary=_summarize(ordered),
                by_side={side:_summarize([x for x in ordered if x['technical']['side']==side])
                         for side in ('LONG','SHORT')}, rows=ordered)


def seal_market(output=OUTPUT):
    _check_plan()
    return historical.base.entry.store(output, market(historical.prepare(market_only=True)))


def _case_scales(targets):
    # Only target identities and source data enter this projection.
    catalog = rank.transfer._features_catalog([x['key'] for x in targets])
    models, rows = {}, []
    for target in targets:
        product, contract, freq, _, stamp, side = target['key']
        digest = target['market_sha256']
        bars, = (frames for source, frames in catalog[product, contract, freq] if source == digest)
        identity = digest, contract, freq
        if identity not in models:
            models[identity] = PercentileTape(bars, contract=contract, frequency=freq)
        cross = dict(physical_contract=contract, frequency=freq, direction=side, bar_end=stamp,
                     **target['identity'])
        result = models[identity].evaluate(cross)
        at = result['bar_end']
        require(result['previous_source'] is not None and result['count'] == target['count'] and
                result['source'] and result['target_source'] == cross['source'], 'ANSWER_TARGET')
        prefix = [bar for bar in bars if rank.transfer._at(bar['bar_end']) <= at]
        require(result == PercentileTape(prefix, contract=contract, frequency=freq).evaluate(cross), 'ANSWER_PREFIX')
        rows.append(dict(key=target['key'], market=digest, view=result))
    return rows


def _geometry_scores(cases):
    def overview(rows):
        return {model:Counter(row['human'] + '/' + verdict(row) for row in rows) for model, verdict in (
            ('percentile63', lambda row:row['view']['verdict']),
            ('rank59', lambda row:row['rank59']), ('q75', lambda row:row['q75']))}
    jm15 = [r for r in cases if (r['key'][0], r['key'][2]) == ('jm','15m')]
    far = [row for row in jm15 if row['human'] == 'FAR']
    require(len(cases) == 54 and len(jm15) == 27 and len(far) == 5, 'ANSWER_COHORT')
    return dict(all=overview(cases), jm15=overview(jm15), jm15_far=far)


def _action_scores(cases, frozen, market_rows):
    case_by_key = {tuple(r['key']):r for r in cases}
    technical_by_source = {r['scale']['target_source']:r for r in market_rows}
    rows = []
    for parent in frozen:
        key = tuple(parent['key'])
        case = case_by_key[key]
        values, facts = case['view'], parent['facts']
        require(values['target_source'] == facts['source'] and values['last_reference'] is not None and
                case['human'] == parent['human_geometry'], 'ACTION_BINDING')
        model = decisions.project(facts, key[-1], values['verdict'])
        old = decisions.project(facts, key[-1], case['rank59'])
        require(old == parent['rank59'], 'RANK_ACTION_PARITY')
        if key[0] == 'jm' and key[2] == '15m':
            live = technical_by_source[values['target_source']]
            require(live['scale'] == values and live['technical']['action'] == model['action'] and
                    live['technical']['before_range'] == model['before'], 'MARKET_ACTION_PARITY')
        rows.append(dict(key=key, cases=case['case_ids'], facts=facts, human_geometry=case['human'],
                         answers=parent['human'], market_volume=parent['market']['volume'],
                         previous_volume=parent['market']['previous_volume'], percentile63=model, rank59=old))
    require(len(rows) == 35 and sum(x['answers']['original']['equal'] is not None for x in rows) == 32,
            'VOLUME_SCOPE')
    groups = {'all':rows, 'jm15':[x for x in rows if x['key'][0]=='jm' and x['key'][2]=='15m']}
    scores = {}
    for group, items in groups.items():
        scores[group] = {}
        for era in ('original','revised'):
            scored = [dict(x, **x['answers'][era]) for x in items]
            scores[group][era] = {lane:{name:decisions.score(scored, name, lane)
                                       for name in ('percentile63','rank59')} for lane in ('actual','equal')}
    return dict(rows=rows, scores=scores)


def review(market_sha, output=OUTPUT):
    _check_plan()
    read, store = historical.d.read, historical.base.entry.store
    sealed = read(output, market_sha)
    require(sealed['protocol'] == PLAN and sealed['archives'] == coverage.PHYSICAL and
            sealed['summary']['count'] == 1379, 'MARKET_SEAL')
    parent = read(rank.OUTPUT, decisions.SOURCE)
    require(parent['protocol'] == rank.PLAN and len(parent['cases']) == 54 and
            all(row['key'][3] <= rank.transfer.SCOPE_END for row in parent['cases']), 'ANSWER_SOURCE')
    targets = [dict(key=case['key'], market_sha256=case['market_sha256'], count=case['view']['count'],
                    identity=dict(confirmed_at=case['view']['known_at'], source=case['view']['target_source'],
                                  height=case['view']['height'])) for case in parent['cases']]
    geometry = _case_scales(targets)
    geometry_pin = store(output, dict(protocol=PLAN, market=market_sha, rows=geometry)).stem
    cases = [dict(row, case_ids=original['case_ids'], human=original['human'], rank59=original['view']['verdict'],
                  q75=original['baseline_verdicts']['q75']) for row, original in zip(geometry, parent['cases'], strict=True)]
    frozen = read(ROOT / 'output/subing-adaptive-61/volume', VOLUME)
    actions = _action_scores(historical.c.short._wire(cases), frozen['rows'], sealed['rows'])
    lanes = rank.view._volume_lanes(cases)
    return store(output, dict(protocol=PLAN, market=market_sha, case_market=geometry_pin, rank=decisions.SOURCE,
                              volume=VOLUME, independent_score=None, geometry=_geometry_scores(cases),
                              cases=cases, actions=actions, historical_volume=lanes))


if __name__ == '__main__':
    hit = seal_market()
    print(hit, flush=True)
    print(review(hit.stem), flush=True)
