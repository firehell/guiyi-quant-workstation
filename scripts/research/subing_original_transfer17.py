"""Reproduce preregistered JM transfer probes from opened physical prefixes only."""
from collections import Counter
from dataclasses import asdict
from datetime import datetime
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from guiyi_quant import subing_original_transfer17 as t
from scripts.research import subing_original_boundary as old
from scripts.research import subing_original_clock_check as clock
from scripts.research.subing_original_batch6 import publish
from scripts.research.subing_original_chain_check import read

ROOT = old.ROOT
OUT = ROOT / 'output/subing-original-evidence-17/transfer'
LOCK = OUT / 'lock.json'
PROTOCOL = 'f395cecd8b4bd3e7978f61ef95e1a5f456ed2aefbd40c757afdaf6408bd35f66'


def encoded(value):
    return (json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, default=str) + '\n').encode()


def charts(sample):
    _, rows, since, through, hashes, tape, days = clock.data(sample)
    warm, events = clock.frames(rows, since, tape, days)
    local, upper = clock.Series('15m'), clock.Series('1d')
    for stream in (local, upper):
        for row in warm[stream.frequency]:
            stream.step(row)
    found = []
    for stamp, day, raw, released in events:
        at = datetime.fromisoformat(stamp)
        minute = clock.c.blind.recorded_minute(raw)
        bar = minute.execution.bar
        if (not minute.active_rank1 or bar.physical_contract != 'JM2605' or bar.product != 'jm'
                or day != str(bar.trading_day) or bar.bar_end != at or minute.received_at != at
                or minute.facts_known_at > at or not str(since) <= day <= str(through)):
            raise ValueError('TRANSFER17_TIMING')
        if '15m' in released:
            local.step(released['15m'])
            if clock.c.golden(*list(local.bars)[-2:]):
                daily = list(upper.bars)
                if len(daily) != 3 or clock.c.end(daily[-1]) >= at or daily[-1]['trading_day'] >= day:
                    raise ValueError('TRANSFER17_DAILY')
                chart = dict(context=list(local.bars), daily_context=daily, cutoff=local.bars[-1]['bar_end'])
                f = clock.c._to_market(chart, {'15m.json': local.source, '1d.json': upper.source})
                if f.cross.bar_end != at or f.trading_day != day:
                    raise ValueError('TRANSFER17_BINDING')
                found.append((f, chart))
        if '1d' in released:
            upper.step(released['1d'])
    if len(found) != {'training': 35, 'development': 19}[sample]:
        raise ValueError('TRANSFER17_COVERAGE')
    return hashes, found


def project(f, rows, prior):
    donors = tuple(r for r in rows if t.b.chart_key(r.factors) != t.b.chart_key(f)
                   and (not prior or (r.factors.cross.bar_end < f.cross.bar_end
                                      and r.factors.cross.confirmed_at < f.cross.confirmed_at)))
    result = t.probe(f, donors, as_of=f.cross.confirmed_at, prior=prior)
    result['scenarios'] = {name: dict(volume=t.volume(result, ratio), conditional=t.conditional(result, ratio))
                           for name, ratio in result['ratios'].items()}
    return result


def compare(cases, prior):
    rows = tuple(cases.values())
    counts = {name: Counter() for name in ('geometry', 'actual', 'hypothetical', 'volume_only')}
    detail = {}

    def score(group, answer, predicted):
        if predicted not in ('NEAR', 'FAR', 'OPEN', 'OBSERVE', 'DO_NOT_OPEN'):
            outcome = 'abstain'
        else:
            outcome = 'agree' if predicted == answer else 'differ'
        counts[group][outcome] += 1
        return outcome

    for key, row in cases.items():
        f = row.factors
        result = project(f, rows, prior)
        if row.near_zero:
            result['geometry_check'] = score('geometry', row.near_zero, result['geometry'])
        checks = []
        for label in row.actions:
            ratio = Fraction(label.evaluated_volume) / Fraction(f.previous_volume)
            predicted = t.conditional(result, ratio)
            probe = t.volume(result, ratio)
            checks.append(dict(ratio=ratio, predicted=predicted, volume_only=probe,
                               check=score('hypothetical' if label.counterfactual else 'actual', label.action, predicted),
                               volume_check=score('volume_only', label.action, probe)))
        detail[key] = dict(result, checks=checks)
    return dict(counts=counts, detail=detail)


def select(markets, rows):
    used = {r.factors.trading_day for r in rows}
    anchors = [(r.factors.cross.height_points, r.near_zero) for r in rows]
    lower = max(x for x, label in anchors if x < 0 and label == 'FAR')
    upper = min(x for x, label in anchors if x < 0 and label == 'NEAR')
    positive = max(x for x, label in anchors if x > 0 and label == 'NEAR')
    choices = {'volume': [], 'negative': [], 'positive': []}
    for f, _ in markets:
        if f.trading_day in used:
            continue
        legacy = t.b.evaluate_boundary(f, rows, as_of=f.cross.confirmed_at)
        if f.regime == 'SUPPORTIVE_LOCAL_RISING' and legacy.geometry == 'NEAR':
            choices['volume'].append(f)
        if lower < f.cross.height_points < upper:
            choices['negative'].append(f)
        if f.cross.height_points > positive:
            choices['positive'].append(f)
    choices['volume'].sort(key=lambda f: (abs(Fraction(f.actual_volume) / Fraction(f.previous_volume) - 1),
                                         f.cross.bar_end))
    choices['negative'].sort(key=lambda f: f.cross.bar_end)
    choices['positive'].sort(key=lambda f: (-f.cross.height_points, f.cross.bar_end))
    chosen = {}
    for group, items in choices.items():
        for f in items:
            if f.trading_day not in used:
                used.add(f.trading_day)
                chosen[f.cross.bar_end.isoformat()] = group
                if list(chosen.values()).count(group) == (2 if group == 'volume' else 1):
                    break
    return chosen, {k: [f.cross.bar_end.isoformat() for f in items] for k, items in choices.items()}


def replay():
    read(ROOT / 'docs/research/subing-original-transfer17.md', PROTOCOL)
    cases = {k: v for k, v in old.prior.training_cases().items() if v.factors.cross.scope == t.b.SCOPE}
    rows = tuple(cases.values())
    if len({t.b.chart_key(row.factors) for row in rows}) != 21 or len(rows) != 21:
        raise ValueError('TRANSFER17_OWNER_SCOPE')
    hashes, markets = {}, []
    for sample in ('training', 'development'):
        hashes[sample], found = charts(sample)
        markets.extend(found)
    selected, groups = select(markets, rows)
    forecasts, visible = {}, {}
    for f, chart in markets:
        stamp = f.cross.bar_end.isoformat()
        forecasts[stamp] = dict(facts=asdict(f), prefix_sha256=sha256(encoded(chart)).hexdigest(),
                                all_others=project(f, rows, False), earlier=project(f, rows, True))
        if stamp in selected:
            visible[stamp] = chart
    if len(forecasts) != 54:
        raise ValueError('TRANSFER17_DUPLICATE')
    sources = {Path(m.__file__).name: sha256(Path(m.__file__).read_bytes()).hexdigest()
               for m in (t, t.b, clock, old.prior)}
    sources[Path(__file__).name] = sha256(Path(__file__).read_bytes()).hexdigest()
    return dict(protocol=PROTOCOL, sources=sources, inputs=hashes, cases={k: asdict(v) for k, v in cases.items()},
                held_out=compare(cases, False), earlier=compare(cases, True), forecasts=forecasts, groups=groups,
                selected=selected, visible=visible, executable=False, blind_score=None)


def seal(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        publish(path, raw)
    digest = sha256(raw).hexdigest()
    read(path, digest)
    return digest


if __name__ == '__main__':
    data = replay()
    print(data['held_out']['counts'], data['earlier']['counts'], data['groups'], data['selected'])
    print(seal(LOCK, encoded(data)))
