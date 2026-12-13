"""Research a single median boundary for all causal same-contract crossing heights."""
from bisect import bisect_left, insort
from collections import Counter
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_adaptive_actions54 as actions
from scripts.research import subing_adaptive_quartile56 as q75
from scripts.research import subing_adaptive_transfer52 as transfer
from scripts.research import subing_adaptive_view53 as view
from scripts.research.subing_original_owner31 import RULE_SHA as A33_ANSWER

PLAN = '46310c5344123022b84023d08630235813fb98b7a69d68ac7aa4935e068c2169'
POLICY = 'subing_adaptive59_physical_all_crosses_median_v1'
OUTPUT = actions.OUTPUT.parent.parent / 'subing-adaptive-59/rank'
SOURCE_56 = 'c98c6ac20936a828c772cc0c8e0e4b24f247e2513888af5206c2efb91727413c'
MINIMUM = 20
W = actions.W


def _require(condition, key):
    if not condition:
        raise ValueError('RANK59_' + key)


def _median(ordered):
    if not ordered:
        return None
    upper = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[upper]
    return (ordered[upper - 1] + ordered[upper]) / 2


class RankTape(q75.CrossTape):
    """The 56 physical crossover index with causal all-prefix median snapshots."""

    def __init__(self, rows, *, contract, frequency):
        super().__init__(rows, contract=contract, frequency=frequency)
        self.prefix = {}
        for events in self.crosses.values():
            values = []
            previous, chain, maximum = None, None, None
            for event in events:
                self.prefix[event['at']] = dict(
                    count=len(values), scale=_median(values) if len(values) >= MINIMUM else None,
                    first_reference_at=events[0]['at'] if values else None,
                    last_reference=previous['known_at'] if previous else None,
                    references_sha256=chain, max_reference=maximum)
                magnitude = abs(event['height'])
                if maximum is None or magnitude > abs(maximum['height']):
                    maximum = event.copy()
                insort(values, magnitude)
                chain = payload_hash((POLICY, chain, event))
                previous = event

    def compare(self, cross, *, as_of=None):
        """Return the median decision and its 56 comparison on the identical target."""
        baseline = super().evaluate(cross, as_of=as_of)
        at = baseline['bar_end']
        active = baseline['previous_source'] is not None
        prefix = self.prefix[at] if active else dict(count=0, scale=None, first_reference_at=None,
                                                      last_reference=None, references_sha256=None, max_reference=None)
        if prefix['last_reference'] is not None:
            _require(prefix['last_reference'] < at and prefix['last_reference'] == baseline['last_reference'], 'CLOCK')
        height = self.targets[at][1]['height'] if active else baseline['height']
        scale = prefix['scale']
        ratio = None
        if not active:
            verdict, reason = 'UNPROVEN', baseline['reason'].removeprefix('QUARTILE56_')
        elif prefix['count'] < MINIMUM:
            verdict, reason = 'UNPROVEN', 'FEWER_THAN_20_PRIOR_CROSSES'
        elif scale is None or scale <= 0:
            verdict, reason = 'UNPROVEN', 'ZERO_REFERENCE_MEDIAN'
        else:
            ratio = str(Fraction(abs(height)) / Fraction(scale))
            verdict, reason = ('NEAR', 'AT_OR_BELOW_MEDIAN') if abs(height) <= scale else ('FAR', 'ABOVE_MEDIAN')
        output = {k: baseline[k] for k in ('contract', 'frequency', 'bar_end', 'known_at', 'direction',
                                           'target_source', 'previous_source')}
        output.update(prefix, policy=POLICY, height=height, ratio=ratio, verdict=verdict, reason='RANK59_' + reason)
        output['source'] = payload_hash(output)
        return output, baseline

    def evaluate(self, cross, *, as_of=None):
        """The pure 49/51 geometry shape, directly usable by account entry rules."""
        return self.compare(cross, as_of=as_of)[0]


def _read_a33(tape, cross, all_rows, sha):
    source = view.ROOT / 'output/subing-original-owner-review' / (A33_ANSWER + '.txt')
    raw = source.read_bytes()
    _require(sha256(raw).hexdigest() == A33_ANSWER, 'A33_ANSWER')
    text, = (line for line in raw.decode().splitlines() if line.startswith('[A33] '))
    _require('比如' in text and '70多' in text and tape.contract == 'JM2401' and tape.frequency == '15m', 'A33_CONTEXT')
    result = tape.evaluate(cross)
    at = result['bar_end']
    current_part, _ = tape.targets[at]
    all_prior = sorted((event for part in tape.crosses.values() for event in part
                        if event['known_at'] < at), key=lambda event: event['at'])
    segment_prior = all_prior if len(tape.crosses) == 1 else [r for r in tape.crosses[current_part] if r['known_at'] < at]
    _require(len(segment_prior) == result['count'], 'A33_REFERENCE_COUNT')
    rows = [row for row in all_rows if transfer._at(row['confirmed_at']) < at]
    vetted_rows = [row for row in rows if view._quality(row) and view._lines(row) is not None]
    line_max = max((dict(at=row['bar_end'], source=row['source'], line=name, value=number)
                    for row in vetted_rows for name, number in zip(('DIF', 'DEA'), view._lines(row), strict=True)),
                   key=lambda x: abs(x['value']))
    return dict(answer_sha256=A33_ANSWER, excerpt=text, source_market_sha256=sha, contract=tape.contract,
                frequency=tape.frequency, target=result, first_input=rows[0]['bar_end'],
                last_input=rows[-1]['bar_end'], prior_completed_line_count=len(vetted_rows),
                all_prior_count=len(all_prior), active_quality_prior_count=len(segment_prior),
                max_absolute_prior=max(all_prior, key=lambda x: abs(x['height'])),
                prior_at_least_70=[r for r in all_prior if abs(r['height']) >= 70],
                max_absolute_prior_macd_line=line_max)


def _answered(root, previous):
    targets = [tuple(case['key']) for case in root['cases']]
    _require(len(set(targets)) == len(targets) == 54 and all(key[3] <= transfer.SCOPE_END for key in targets), 'ANSWERED_SCOPE')
    catalog = transfer._features_catalog(targets)
    comparators = {tuple(case['key']): case['view'] for case in previous['cases']}
    models, results = {}, []
    a33 = None
    for key, case in zip(targets, root['cases'], strict=True):
        feature = case['feature']
        source = feature['market_sha256']
        bars, = (bars for digest, bars in catalog[key[:3]] if source == digest)
        identity = source, key[1], key[2]
        if identity not in models:
            models[identity] = RankTape(bars, contract=key[1], frequency=key[2])
        model = models[identity]
        cross = dict(physical_contract=key[1], frequency=key[2], bar_end=key[-2], direction=key[-1],
                     confirmed_at=feature['confirmed_at'], source=feature['source'], height=feature['height'])
        result, q = model.compare(cross)
        _require(q['source'] == comparators[key]['source'] and result['target_source'] == feature['source'] and
                 result['previous_source'] is not None, '56_PHYSICAL_IDENTITY')
        cropped = [bar for bar in bars if transfer._at(bar['bar_end']) <= result['bar_end']]
        _require(result == RankTape(cropped, contract=key[1], frequency=key[2]).evaluate(cross), 'CROPPED_PREFIX')
        if 'A33' in case['case_ids']:
            a33 = _read_a33(model, cross, cropped, source)
        results.append(dict(key=key, case_ids=case['case_ids'], human=case['human'], market_sha256=source,
                            baseline_verdicts=dict(case['verdicts'], q75=q['verdict']), view=result))
    _require(a33 is not None, 'A33_COHORT')
    return results, a33


def _walk(old_actions, case_decisions):
    wanted = {tuple(row['key']): row for row in old_actions['cases']
              if row['status'] == 'BOUND' and actions.action_class(row['human']['original'])}
    technical, folds, gating, seen = [], {}, [], set()
    for n, digest in W.FOLDS.items():
        fold = W.tapes.load_fold(n)
        _require(sha256(W.tapes.universe._bytes(fold)).hexdigest() == digest and
                 fold['test_through'] <= transfer.SCOPE_END, 'TEST_FOLD')
        per_fold = []
        for segment in W.tapes.iter_fold_segments(n):
            if not segment['crossings']['15m']:
                continue
            tape = W.base.entry.Tape(W.Physical(segment).item)
            model = RankTape(tape.rows['15m'], contract=tape.contract, frequency='15m')
            for cross in segment['crossings']['15m']:
                key = transfer._key(cross['product'], cross['physical_contract'], cross['frequency'],
                                    cross['trading_day'], cross['bar_end'], cross['direction'])
                _require(key[3] in fold['test_days'] and key not in seen, 'OWNED_TARGET')
                seen.add(key)
                ref = tape.judge(cross)
                rank, q = model.compare(cross)
                new, base = (W.f.apply_rules(ref, cross, scale=s) for s in (rank, q))
                item = dict(key=key, rank=rank, q75=q['verdict'], q75_source=q['source'],
                            rank_action=new['action'], q75_action=base['action'],
                            entry_reason=new['reason'], range_reason=new['range_reason'])
                per_fold.append(item)
                if key in wanted:
                    old = wanted[key]
                    reference = actions.project(ref, ref, cross, cross['half_median']['reason'], old['human_geometry'])
                    _require(rank == case_decisions[key] and old['fold'] == n and reference == old['technical']['half']
                             and ref['source'] == old['target_source'], 'JOIN_ACTION')
                    projected = actions.project(new, ref, cross, rank['reason'], old['human_geometry'])
                    human = old['human']
                    scores = {k: 'MATCH' if actions.action_class(human[k]) == projected['action_class'] else 'DISAGREE'
                              for k in ('original', 'revised')}
                    gating.append(dict(key=key, ids=old['case_ids'], volume=old['volume'], human=human, technical=projected,
                                       q75_action=base['action'], scores=scores))
        folds[n] = dict(source=digest, **_counts(per_fold))
        technical.extend(per_fold)
    _require(len(technical) == len(seen) == 806 and len(gating) == len(wanted) == 14, 'WALK_SCOPE')
    counts = _counts(technical)
    _require(counts['q75_geometry'] == {'NEAR': 324, 'FAR': 242, 'UNPROVEN': 240}, '56_REFERENCE_TOTAL')
    return dict(folds=folds, overview=counts, rows=technical), dict(cases=gating, scores={
        k: Counter(item['scores'][k] for item in gating) for k in ('original', 'revised')})


def _counts(rows):
    return dict(count=len(rows), geometry=Counter(r['rank']['verdict'] for r in rows),
                q75_geometry=Counter(r['q75'] for r in rows),
                action=Counter(r['rank_action'] for r in rows), q75_action=Counter(r['q75_action'] for r in rows),
                geometry_transitions=Counter(r['q75'] + '→' + r['rank']['verdict'] for r in rows),
                action_transitions=Counter(r['q75_action'] + '→' + r['rank_action'] for r in rows))


def report():
    doc = (view.ROOT / 'docs/research/subing-adaptive-rank59.md').read_bytes()
    _require(sha256(doc.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PROTOCOL')
    root = actions.archive._read(f'output/subing-adaptive-52/transfer/{view.BASE}.json', view.BASE)
    q = actions.archive._read(f'output/subing-adaptive-56/quartile/{SOURCE_56}.json', SOURCE_56)
    old = actions.archive._read(f'output/subing-adaptive-54/actions/{q75.SOURCE_54}.json', q75.SOURCE_54)
    cases, a33 = _answered(root, q)
    counts = Counter(actions.archive._grade(r['human'], r['view']['verdict']) for r in cases)
    comparisons = view._baseline_pairs(cases)
    for method in comparisons.values():
        method['rank59'] = method.pop('screen')
    walk, gating = _walk(old, {r['key']: r['view'] for r in cases})
    return dict(protocol=PLAN, policy=POLICY, independent_score=None, source_52=view.BASE, source_56=SOURCE_56,
                source_54=q75.SOURCE_54, prefix_verified=len(cases), scores=counts, comparisons=comparisons,
                opposites=view._opposites(cases), a33=a33, cases=cases, gated=gating, walk=walk,
                historical_volume=view._volume_lanes(cases))


def study(output=OUTPUT):
    return W.base.entry.store(output, report())


if __name__ == '__main__':
    print(study())
