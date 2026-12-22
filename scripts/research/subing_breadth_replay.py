"""Native-only paired controls for the dynamic study. Never revise the prior runs."""
from bisect import bisect_left
from dataclasses import replace
from datetime import date
from decimal import Context, Decimal as D, localcontext
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from app.backtest_center.execution_ticks import execution_tick
from scripts.research import subing_dynamic_management as management
from scripts.research import subing_dynamic_replay as old
from scripts.research import subing_dynamic_signals as signals
from scripts.research.subing_atr_breadth import PRODUCTS
from scripts.research.subing_course_market import check

AT = signals.AT
ROOT = old.ROOT / 'output/subing-breadth-20261222'
WINDOWS = ('universe', 'forward')
ARMS = ('cash', 'stand', 'width', 'adaptive')
VERSION = 'subing_course_breadth_v1'
CASH = 'BREADTH_MEAN_RANGE_CLOSE'
FIELDS = ('product', 'window', 'start', 'end', 'files', 'rank', 'engine', 'execution', 'rollover',
          'segments', 'physical_contracts', 'factors', 'risk_minutes', 'minutes', 'preopen')


def protocol():
    doc = old.ROOT / 'docs/research/subing-breadth.md'
    raw, _ = doc.read_bytes().split('\n## 结果'.encode(), 1)
    return sha256(raw).hexdigest()


def pins():
    path = Path(__file__)
    return dict(old.pins(), **{path.name: sha256(path.read_bytes()).hexdigest()})


def mean_range(rows, at):
    """Fourteen past true ranges need fifteen completed bars strictly before the signal."""
    if len(rows) != 15 or any(r['epoch'] != rows[-1]['epoch'] for r in rows):
        return None
    total = D(0)
    previous = None
    for r in rows:
        end, confirmed = AT(r['bar_end']), AT(r['confirmed_at'])
        check(r['quality'] == 'VERIFIED' and r['completed'] and r['source'] and end <= confirmed < at
              and (previous is None or previous[0] < end), 'RANGE_CLOCK')
        high, low, close = (D(str(r[k])) for k in ('high', 'low', 'close'))
        check(high >= close >= low > 0, 'RANGE_PRICE')
        if previous:
            total += max(high, previous[1]) - min(low, previous[1])
        previous = end, close
    return total / 14 if total > 0 else None


def width(part, event):
    freq, at = event['frequency'], AT(event['at'])
    ends = part.ends[freq]
    i = bisect_left(ends, at)
    bars = part.data[freq]
    check(part.contract == event['contract'] and i < len(ends) and ends[i] == at and
          bars[i]['source'] == event['source'] and bars[i]['trading_day'] == event['trading_day'], 'RANGE_SOURCE')
    past = bars[max(i-15, 0):i]
    tr = mean_range(past, at) if past and past[-1]['epoch'] == bars[i]['epoch'] else None
    tick = execution_tick(part.product, date.fromisoformat(event['trading_day']))
    check(tick > 0, 'TICK')
    return dict(mean_tr=str(tr) if tr else None, tick=str(tick),
                past=digest([r['source'] for r in past]), count=len(past))


def assess(event, band, arm):
    check(arm in ARMS and event['reason'] == 'PASS' and event['action'] == 'OPEN', 'UNQUALIFIED')
    label = event['attention']
    check(label['active'] is True and AT(label['known_at']) < AT(event['at']) and
          label['side'] in ('LONG', 'SHORT') and 0 <= D(label['efficiency']) <= 1, 'FOCUS')
    follow = label['side'] == event['side'] and D(label['efficiency']) >= D('0.5')
    target = D(band['mean_tr']) if band['mean_tr'] is not None else None
    check((target is None or target > 0) and D(band['tick']) > 0, 'BAND')
    take = target is not None and (arm == 'cash' or (arm == 'adaptive' and not follow))
    result = dict(event, band=dict(band, follow=follow, take=take))
    if arm in ('width', 'adaptive') and (target is None or target < 8 * D(band['tick'])):
        result['band']['take'] = False
        result.update(action='SKIP', reason='UNKNOWN_WIDTH' if target is None else 'LOW_WIDTH')
    return result


def stand(physical, rank, points, labels, variant):
    # Use the real watch state machine. A passing cross inside the
    # confirmation interval must leave a live watch, not a fabricated fill.
    view = {k: {f: {at: dict(r, in_box=True) if r['break_status'] == 'OUTSIDE' else r
                    for at, r in series.items()} for f, series in group.items()} for k, group in points.items()}
    events = signals.observations(physical, rank, view, labels, variant)
    for e in events:
        point = points[e['contract']][e['frequency']][AT(e['at'])]
        e['structure'] = point
        if point['break_status'] == 'OUTSIDE' and e['reason'] == 'RANGE':
            e['reason'] = 'AWAIT_PLATFORM'
    return events


def transform(physical, baseline, waiting):
    result = {}
    for arm in ARMS:
        events = baseline if arm == 'cash' else waiting
        result[arm] = [assess(e, width(physical[e['contract']], e), arm)
                       if e['reason'] == 'PASS' else e for e in events]
    return result


def cuts(physical, groups, labels, variant, streams, samples):
    proofs = {a: [] for a in ARMS}
    for sample in samples:
        key, day = sample['contract'], sample['through']
        rank = [r for r in groups[key] if r['trading_day'] <= day]
        stop = AT(groups[key][len(rank)]['first_session_open'])
        raw = physical[key].item

        def clip(rows):
            return [r for r in rows if r['trading_day'] <= day and AT(r['bar_end']) < stop
                    and AT(r['confirmed_at']) < stop]

        data = {f: clip(v['bars']) for f, v in raw['frequencies'].items()}
        item = dict(product=raw['product'], physical_contract=key,
                    frequencies={f: dict(bars=rows) for f, rows in data.items()},
                    crossings={f: clip(rows) for f, rows in raw['crossings'].items()})
        subset = {key: SimpleNamespace(contract=key, product=physical[key].product, item=item, data=data,
                                       ends={f: [AT(r['bar_end']) for r in v] for f, v in data.items()})}
        points = signals.structures(subset)
        early_labels = {d: label for d, label in labels.items() if d <= day}
        plain = signals.observations(subset, rank, points, early_labels, variant)
        held = stand(subset, rank, points, early_labels, variant)
        for arm, early in transform(subset, plain, held).items():
            full = [e for e in streams[arm] if e['contract'] == key and e['trading_day'] <= day]
            check(early and early == full, 'BREADTH_CUTOFF')
            proofs[arm].append(dict(contract=key, through=day, events=len(early), sha256=digest(early)))
    return proofs


def prepare(window, product, inputs, loader, ctx, variant):
    check(window in WINDOWS and product in PRODUCTS and variant in ('focus', 'portfolio'), 'SCOPE')
    labels, groups, _, points = ctx
    base, raw = old.prepare(window, product, inputs, loader, variant, ctx)
    waiting = stand(inputs[-1], inputs[2], points, labels, variant)
    streams = transform(inputs[-1], raw, waiting)
    proof = cuts(inputs[-1], groups, labels, variant, streams, base['prefixes'])
    prepared = {}
    for arm, events in streams.items():
        frozen = dict(base, arm=arm, breadth=VERSION, modules=dict(base['modules'], **pins()),
                      holding=management.VERSION + '_' + arm, study_protocol=protocol(),
                      filters=digest(events), prefixes=proof[arm], parent_input=base['input_sha256'])
        del frozen['input_sha256']
        frozen['input_sha256'] = digest(frozen)
        prepared[arm] = frozen, events
    return prepared


def snapshot(frozen, events, arm, ticks, variant):
    check(frozen['arm'] == arm in ARMS and ticks in (1, 2) and variant in ('focus', 'portfolio')
          and frozen['filters'] == digest(events) and frozen['study_protocol'] == protocol()
          and frozen['input_sha256'] == digest({k: v for k, v in frozen.items() if k != 'input_sha256'}),
          'BREADTH_INPUT')
    chosen = signals.schedule(events, variant)
    snap = old.snapshot(frozen, variant, ticks, chosen)
    snap['decision_policy'] = '_'.join((VERSION, arm, variant))
    return snap, chosen


def favorable(lots, sign, close, threshold):
    qty = sum(lot.quantity for lot in lots)
    check(qty > 0 and sign in (-1, 1) and threshold > 0 and close > 0, 'TAKE_POSITION')
    return sum(sign * (close - lot.price) * lot.quantity for lot in lots) >= qty * threshold


class Manager(management.Manager):
    def queue(self, intent):
        super().queue(intent)
        self.threshold = self.targets[intent.bar_end]

    def _time_exit(self, bar, gross):
        reason = super()._time_exit(bar, gross)
        if reason or self.threshold is None or self.state.period.handover_evidence_id is not None:
            return reason
        position = self.book.positions[bar.contract]
        sign = 1 if position.side == 'LONG' else -1
        if favorable(position.lots, sign, bar.close, self.threshold):
            check(gross > 0, 'TAKE_GROSS')
            return CASH
        return None


def build(inputs, points, frozen, events, arm, ticks, variant, run_type=management.DynamicRun):
    specs, segments, rank, minutes, physical = inputs
    snap, selected = snapshot(frozen, events, arm, ticks, variant)
    uid = digest(snap)
    legs = [(replace(c, initial_capital=D('1000000'), slippage_ticks=ticks,
                     strategy_id=snap['decision_policy']), p, cost) for c, p, cost in specs]
    cfg = replace(legs[0][0], end=legs[-1][0].end)
    run = run_type(cfg, uid, legs, {c.contract: cost for c, _, cost in legs}, segments, rank, snap, lambda _: None)
    policy = management.Policy(uid, legs, physical, selected, ticks, variant, points)
    lookup = {(AT(e['at']), e['contract'], e['frequency']): e['band'] for e in events if e['reason'] == 'PASS'}
    policy.managers = {k: Manager(p, policy.book, policy.managed, variant, points[k]) for k, p in physical.items()}
    for manager in policy.managers.values():
        manager.targets = {}
    for at, signal in selected.items():
        band = lookup[at, signal['contract'], signal['frequency']]
        policy.managers[signal['contract']].targets[at] = D(band['mean_tr']) if band['take'] else None
    run.policy, run.schedule, run.filters, run.minutes, run.applications = policy, selected, events, minutes, []
    return run


def one(folder, inputs, points, frozen, events, arm, ticks):
    from app.backtest_center.native_plus import run_engine
    from scripts.research.subing_dynamic_audit import audit

    snap, selected = snapshot(frozen, events, arm, ticks, 'focus')
    uid = digest(snap)
    path = folder / (uid + '.json')
    check(path.resolve() == path, 'EVIDENCE_PATH')
    if not path.exists():
        run = build(inputs, points, frozen, events, arm, ticks, 'focus')
        check(run.snapshot == snap, 'RUN_SNAPSHOT')
        result = run_engine(run)
        old.original.seal(path, dict(run_id=uid, result=result, snapshot=snap, result_sha256=digest(result)))
        del run, result
        gc.collect()
    record = json.loads(path.read_bytes())
    result = record['result']
    report = result['report']
    check(record['run_id'] == uid == digest(record['snapshot']) and record['result_sha256'] == digest(result)
          and report['filters'] == events and D(report['evaluation_initial_equity']) == D('1000000')
          and report['evaluation_initial_position'] == 'FLAT'
          and AT(report['evaluation_start_at']) == AT(inputs[2][0]['first_session_open'])
          and report['input_minute_count'] == sum(len(p.minutes) for _, p, _ in inputs[0])
          and result['summary']['physical_contracts'] == list(inputs[-1])
          and digest(report['dated_cost_profiles']) == digest({c.contract: t.snapshot() for c, _, t in inputs[0]})
          and all(report[k] == snap[k] for k in ('decision_policy', 'availability_policy', 'money_policy'))
          and [{k: v for k, v in a.items() if k != 'status'} for a in report['applications']] == list(selected.values()),
          'RUN_READBACK')
    stats = audit(result, inputs[0], inputs[2], ticks)
    proof = dict(run_id=uid, result_sha256=record['result_sha256'], audit_pins=old.audit_pins(), **stats)
    old.original.seal(folder / (uid + '-' + digest(proof) + '.audit'), proof)
    print('VERIFIED', snap['window'], snap['product'], arm, ticks, stats['wins'], stats['closed'], stats['net'],
          flush=True)
    return dict(run_id=uid, audit_sha256=digest(proof), result_sha256=record['result_sha256'])


def execute(window, product, inputs, labels, loader):
    folder = ROOT / window / product
    check(folder.resolve() == folder and product in PRODUCTS and window in WINDOWS, 'DIRECTORY')
    folder.mkdir(parents=True, exist_ok=True)
    start, history, audit = pins(), protocol(), old.audit_pins()
    ctx = old.context(window, product, inputs)
    prepared = prepare(window, product, inputs, loader, ctx, 'focus')
    runs = []
    for arm, (frozen, events) in prepared.items():
        for ticks in (1, 2):
            with localcontext(Context(prec=28)):
                check((start, history, audit) == (pins(), protocol(), old.audit_pins()), 'SOURCE_DRIFT')
                runs.append(one(folder, inputs, ctx[-1], frozen, events, arm, ticks))
            gc.collect()
    check((start, history, audit) == (pins(), protocol(), old.audit_pins()), 'SOURCE_DRIFT')
    proof = dict(window=window, product=product, runs=runs, pins=start, study_protocol=history, audit=audit)
    old.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
    print('GROUP', window, product, len(runs), flush=True)


if __name__ == '__main__':
    old.original.main(execute, __file__)
