"""Last two post-review entry controls. All matching, executions and fees stay in Backtest Center."""
from decimal import Context, Decimal as D, localcontext
from hashlib import sha256
import gc
import os
from pathlib import Path
import re
import sys
from types import SimpleNamespace

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_dynamic_diagnosis as prior
from scripts.research.subing_course_market import check

AT, replay, signals = prior.AT, prior.replay, prior.signals
ROOT = replay.OUTPUT / 'entry'
STEPS = ('space', 'a16')


def sources():
    script = Path(__file__)
    return dict(prior.sources(), **{script.name: sha256(script.read_bytes()).hexdigest()})


def proposal():
    paragraph, = [s for s in replay.PROTOCOL.read_text().split('\n') if s.startswith('**空间与 A16 的追加约定**')]
    return digest([prior.proposal(), paragraph])


def qualifies(e, point):
    if not (re.fullmatch('JM[0-9]{4}', e['contract']) and e['frequency'] == '15m' and e['kind'] == 'CROSS'
            and e['side'] == 'LONG' and e['near'] == 'NEAR' and e['reason'] == 'UPPER_EMA'
            and e['aligned'] and e['opening'] == 'P17_RANGE_EXIT_CONFIRMED'
            and (e['turns'] < 3 or e['impulse']) and point['ready'] and not point['false_break']
            and point['break_status'] != 'OPPOSITE' and not (point['stage'] == 'LATE' and point['trend'] == 'LONG')):
        return False
    prior_bars = e['prior']
    return ([u['frequency'] for u in prior_bars] == ['30m', '60m'] and
            all(u.get('known') and AT(u['known']) < AT(e['at']) and u.get('source') and
                u.get('slope') is not None and D(u['slope']) < 0 for u in prior_bars))


def revise(events, points, step):
    check(step in STEPS, 'ENTRY_CONTROL')
    adopted, result = set(), []
    for event in events:
        key = (event['contract'], event['frequency'], event['side'], AT(event['cross_at']))
        at = AT(event['at'])
        if key in adopted:
            check(event['kind'] == 'BREAK' and key[-1] < at, 'ENTRY_DUPLICATE')
            continue
        point = points[key[0]][key[1]][at]
        check(point['source'] == event['source'], 'ENTRY_STRUCTURE')
        e = dict(event, structure=point)
        if step == 'a16' and qualifies(e, point):
            check(at == key[-1], 'ENTRY_TIME')
            adopted.add(key)
            e.update(reason='PASS', action='OPEN', a16_same_slope=True)
        result.append(e)
    return result


def observe(physical, rank, points, labels, step):
    view = {key: {f: {at: dict(pt, in_box=False, space_long=None, space_short=None) for at, pt in series.items()}
                  for f, series in group.items()} for key, group in points.items()}
    return revise(signals.observations(physical, rank, view, labels, 'daily'), points, step)


def prefixes(physical, groups, labels, events, samples, step):
    proof = []
    for sample in samples:
        key, day = sample['contract'], sample['through']
        rank = [d for d in groups[key] if d['trading_day'] <= day]
        stop = AT(groups[key][len(rank)]['first_session_open'])
        raw = physical[key].item

        def clip(rows):
            return [r for r in rows if r['trading_day'] <= day and AT(r['bar_end']) < stop
                    and AT(r['confirmed_at']) < stop]

        data = {f: clip(v['bars']) for f, v in raw['frequencies'].items()}
        item = dict(product=raw['product'], physical_contract=key,
                    frequencies={f: dict(bars=rows) for f, rows in data.items()},
                    crossings={f: clip(rows) for f, rows in raw['crossings'].items()})
        subset = {key: SimpleNamespace(contract=key, item=item, data=data)}
        early = observe(subset, rank, signals.structures(subset), labels, step)
        expected = [e for e in events if e['contract'] == key and e['trading_day'] <= day]
        check(early and early == expected, 'ENTRY_PREFIX')
        proof.append(dict(contract=key, through=day, events=len(early), sha256=digest(early)))
    return proof


def snapshot(base, events, cuts, step, ticks, pins, history):
    frozen = dict(base, post_review=prior.proposal(), entry_review=history, entry_adjustment=step,
                  modules=dict(base['modules'], **pins), prefixes=cuts, filters=digest(events),
                  reference_input=base['input_sha256'])
    snap, chosen = prior.snapshot(frozen, events, 'confirmed', ticks)
    snap.update(decision_policy=snap['decision_policy'] + '_' + step)
    return snap, chosen


def execute(window, product, inputs, labels, loader):
    check((window, product) in prior.SCOPE, 'ENTRY_SCOPE')
    folder = ROOT / window / product
    check(folder.resolve() == folder, 'ENTRY_FOLDER')
    folder.mkdir(parents=True, exist_ok=True)
    pins, history, audit = sources(), proposal(), replay.audit_pins()
    ctx = replay.context(window, product, inputs)
    base, _ = replay.prepare(window, product, inputs, loader, 'daily', ctx)
    runs = []
    for step in STEPS if product == 'jm' else STEPS[:1]:
        events = observe(inputs[-1], inputs[2], ctx[-1], ctx[0], step)
        cuts = prefixes(inputs[-1], ctx[1], ctx[0], events, base['prefixes'], step)
        for ticks in (1, 2):
            with localcontext(Context(prec=28)):
                snap, chosen = snapshot(base, events, cuts, step, ticks, pins, history)
                check(pins == sources() and history == proposal() and audit == replay.audit_pins(), 'ENTRY_DRIFT')
                runs.append(prior.one(folder, inputs, ctx[-1], events, snap, chosen))
            gc.collect()
    check(pins == sources() and history == proposal() and audit == replay.audit_pins(), 'ENTRY_DRIFT')
    proof = dict(window=window, product=product, entry_review=history, runs=runs, pins=pins, audit=audit)
    replay.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
    print('GROUP', window, product, len(runs), flush=True)


if __name__ == '__main__':
    replay.original.main(execute, __file__)
