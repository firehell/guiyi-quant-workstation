"""Research the previous 20 physical crossover heights without answer labels."""
from bisect import bisect_left
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256

from app.market_data.research_inputs import payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_adaptive_actions54 as actions
from scripts.research import subing_adaptive_transfer52 as transfer
from scripts.research import subing_adaptive_view53 as view

PLAN = '4830a1f7e66ac7358d04944abd2eb86d012616ceb67edd1e80380ee3803d0d5a'
POLICY = 'subing_adaptive56_physical_crossover_abs_q75_v1'
OUTPUT = actions.OUTPUT.parent.parent / 'subing-adaptive-56/quartile'
SOURCE_53 = 'ac977703dad9cf2a0a1839fd3862b0b7365622066d96aee71dd29daaa3f5bdbf'
SOURCE_54 = 'd3a6f1559c36a8323408667cd5810954fc9193d171de78857df2fd622dcbf8cb'
REFERENCE_COUNT = 20
Q75_RANK = 15
W = actions.W


def _require(valid, reason):
    if not valid:
        raise ValueError('QUARTILE56_' + reason)


def classify(height, history):
    """Classify a finite market height with the fixed twenty preceding heights."""
    _require(height.is_finite() and all(x.is_finite() for x in history), 'HEIGHT')
    _require(len(history) <= REFERENCE_COUNT, 'COUNT')
    if len(history) < REFERENCE_COUNT:
        return dict(verdict='UNPROVEN', reason='QUARTILE56_FEWER_THAN_20_PRIOR_CROSSES', scale=None, ratio=None)
    scale = sorted(map(abs, history))[Q75_RANK - 1]
    if scale <= 0:
        return dict(verdict='UNPROVEN', reason='QUARTILE56_ZERO_REFERENCE', scale=scale, ratio=None)
    ratio = Fraction(abs(height)) / Fraction(scale)
    verdict, reason = ('NEAR', 'AT_MOST_HALF_Q75') if ratio <= Fraction(1, 2) else (
        ('FAR', 'AT_LEAST_Q75') if ratio >= 1 else ('UNPROVEN', 'BETWEEN_HALF_AND_Q75'))
    return dict(verdict=verdict, reason='QUARTILE56_' + reason, scale=scale, ratio=str(ratio))


class CrossTape:
    """Index completed crossovers from one verified 47A-shaped physical bar stream."""

    def __init__(self, rows, *, contract, frequency):
        self.contract, self.frequency = contract, frequency
        self.targets = {}
        self.ends, self.crosses = defaultdict(list), defaultdict(list)
        previous, seen, part = None, None, 0
        for row in rows:
            at = transfer._at(row['bar_end'])
            _require((seen is None or seen < at) and (row.get('contract', contract), row.get('frequency', frequency))
                     == (contract, frequency), 'PHYSICAL_ORDER')
            seen = at
            lines = view._lines(row)
            if not view._quality(row) or lines is None or row.get('epoch') is None or not row.get('confirmed_at'):
                previous = None
                part += 1
                continue
            known = transfer._at(row['confirmed_at'])
            if at > known:
                previous = None
                part += 1
                continue
            if previous is not None:
                old_epoch, old_lines, old_known, old_source = previous
                if old_epoch != row['epoch'] or old_known >= at:
                    part += 1
                else:
                    point = cross_point(tuple(map(float, old_lines)), *map(float, lines))
                    direction = {'GOLDEN': 'LONG', 'DEATH': 'SHORT'}.get(point.cross)
                    if direction:
                        event = dict(at=at, known_at=known, height=Decimal(str(point.height)), direction=direction,
                                     source=row['source'], previous_source=old_source)
                        self.targets[at] = part, event
                        self.ends[part].append(at)
                        self.crosses[part].append(event)
            previous = row['epoch'], lines, known, row['source']

    def evaluate(self, cross, *, as_of=None):
        """Return the source-bound 49/51 geometry shape for one observed 47A crossover."""
        at, known = map(transfer._at, (cross['bar_end'], cross['confirmed_at']))
        _require((cross['physical_contract'], cross['frequency']) == (self.contract, self.frequency)
                 and at <= known and cross['source'] and cross['direction'] in ('LONG', 'SHORT'), 'TARGET_CONTRACT')
        target_source = cross['source']
        height = Decimal(str(cross['height']))
        _require(height.is_finite(), 'NONFINITE_TARGET')
        refs, event = [], None
        reason = 'TARGET_CROSS_UNPROVEN'
        if as_of is not None and transfer._at(as_of) < known:
            reason = 'TARGET_NOT_YET_CONFIRMED'
        elif at in self.targets:
            part, event = self.targets[at]
            if (event['known_at'], event['source'], event['direction']) != (known, target_source, cross['direction']) or (
                    event['height'].quantize(transfer.RESOLUTION) != height.quantize(transfer.RESOLUTION)):
                reason = 'TARGET_SOURCE_OR_HEIGHT_MISMATCH'
            else:
                end = bisect_left(self.ends[part], at)
                refs = [ref.copy() for ref in self.crosses[part][max(0, end - REFERENCE_COUNT):end]]
                _require(all(ref['known_at'] < at for ref in refs), 'REFERENCE_CLOCK')
                reason = None
        result = (dict(verdict='UNPROVEN', reason='QUARTILE56_' + reason, scale=None, ratio=None) if reason else
                  classify(event['height'], [ref['height'] for ref in refs]))
        result.update(policy=POLICY, contract=self.contract, frequency=self.frequency, bar_end=at, known_at=known,
                      direction=cross['direction'], target_source=target_source, height=height,
                      last_reference=refs[-1]['known_at'] if refs else None, count=len(refs), references=refs,
                      previous_source=event['previous_source'] if event and reason is None else None)
        result['source'] = payload_hash(result)
        return result


def _gating(frozen, geometry):
    wanted = {tuple(r['key']): r for r in frozen['cases']
              if r['status'] == 'BOUND' and actions.action_class(r['human']['original'])}
    projections = []
    for n in sorted({r['fold'] for r in wanted.values()}):
        current = {key for key, row in wanted.items() if row['fold'] == n}
        for segment in W.tapes.iter_fold_segments(n):
            crosses = {transfer._key(c['product'], c['physical_contract'], c['frequency'], c['trading_day'],
                                      c['bar_end'], c['direction']): c for c in segment['crossings']['15m']}
            keys = current & crosses.keys()
            if not keys:
                continue
            tape = W.base.entry.Tape(W.Physical(segment).item)
            model = CrossTape(tape.rows['15m'], contract=tape.contract, frequency='15m')
            for key in sorted(keys):
                cross, item = crosses[key], wanted[key]
                ref = tape.judge(cross)
                half = actions.project(ref, ref, cross, cross['half_median']['reason'], item['human_geometry'])
                _require(half == item['technical']['half'] and ref['source'] == item['target_source'], 'FOLD_REFERENCE')
                new = model.evaluate(cross)
                _require(new == geometry[key], 'FOLD_PHYSICAL_PARITY')
                signal = W.f.apply_rules(ref, cross, scale=new)
                technical = actions.project(signal, ref, cross, new['reason'], item['human_geometry'])
                human = item['human']
                _require(actions.action_class(human['revised']) is not None, 'LATEST_HUMAN')
                grades = {label: 'MATCH' if actions.action_class(human[label]) == technical['action_class'] else
                          'DISAGREE' for label in ('original', 'revised')}
                projections.append(dict(key=key, ids=item['case_ids'], fold=n, volume=item['volume'],
                                        volume_ratio=item['volume_ratio'], human=human, technical=technical,
                                        baseline=item['technical'], scores=grades))
    _require(len(projections) == len(wanted) == 14 and len({r['key'] for r in projections}) == 14, 'GATED_SCOPE')
    return dict(cases=projections, scores={label: dict(Counter(r['scores'][label] for r in projections))
                                         for label in ('original', 'revised')})


def report():
    doc = (view.ROOT / 'docs/research/subing-adaptive-quartile56.md').read_bytes()
    _require(sha256(doc.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN, 'PROTOCOL')
    frozen = actions.archive._read(f'output/subing-adaptive-52/transfer/{view.BASE}.json', view.BASE)
    old_view = actions.archive._read(f'output/subing-adaptive-53/view/{SOURCE_53}.json', SOURCE_53)
    old_actions = actions.archive._read(f'output/subing-adaptive-54/actions/{SOURCE_54}.json', SOURCE_54)
    keys = [tuple(r['key']) for r in frozen['cases']]
    _require(len(set(keys)) == len(keys) == 54 and all(key[3] <= transfer.SCOPE_END for key in keys), 'ANSWERED_SCOPE')
    universe = transfer._features_catalog(keys)
    screens = {tuple(r['key']): r['view']['verdict'] for r in old_view['cases']}
    cases, models = [], {}
    for key, row in zip(keys, frozen['cases'], strict=True):
        feature = row['feature']
        identity = feature['market_sha256']
        bars, = (bars for digest, bars in universe[key[:3]] if digest == identity)
        index = (identity, key[1], key[2])
        if index not in models:
            models[index] = CrossTape(bars, contract=key[1], frequency=key[2])
        cross = dict(physical_contract=key[1], frequency=key[2], bar_end=key[-2], direction=key[-1],
                     confirmed_at=feature['confirmed_at'], source=feature['source'], height=feature['height'])
        result = models[index].evaluate(cross)
        cropped = [bar for bar in bars if transfer._at(bar['bar_end']) <= transfer._at(key[-2])]
        _require(result == CrossTape(cropped, contract=key[1], frequency=key[2]).evaluate(cross), 'PREFIX')
        _require(result['previous_source'] is not None, 'ANSWERED_CROSS_IDENTITY')
        cases.append(dict(key=key, case_ids=row['case_ids'], human=row['human'], market_sha256=identity,
                          baseline_verdicts=dict(row['verdicts'], screen28=screens[key]), view=result))
    comparisons = view._baseline_pairs(cases)
    for row in comparisons.values():
        row['quartile56'] = row.pop('screen')
    grades = dict(Counter(actions.archive._grade(r['human'], r['view']['verdict']) for r in cases))
    return dict(protocol=PLAN, policy=POLICY, independent_score=None, source_52=view.BASE, source_53=SOURCE_53,
                source_54=SOURCE_54, scores=grades, comparisons=comparisons, prefix_verified=len(cases),
                opposites=view._opposites(cases), gated=_gating(old_actions, {r['key']: r['view'] for r in cases}),
                historical_volume=view._volume_lanes(cases), cases=cases)


def study(output=OUTPUT):
    return W.base.entry.store(output, report())


if __name__ == '__main__':
    print(study())
