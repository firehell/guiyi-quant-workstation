"""Read immutable Backtest Center runs. Compare actual completed rounds, never simulate alternatives."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
import gc
import json
from statistics import median

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_sensitivity_report as baseline, subing_four_cases as cards
from scripts.research import subing_four_holding as holding, subing_four_replay as lab
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study

report, audit, old = baseline.report, baseline.audit, baseline.old
ARMS, signals, cross = lab.ARMS, lab.signals, lab.cross
SENSITIVITY = 'af835a9ab63bc00a39592e5328e480adbf476e869bf5fccc7e349ad35405d58c'
BASE = ('rules', 'discretion', 'hour_rules', 'previous60')
COMPARE = dict(core=('rules',), local=('core', 'rules'), probe=('local', 'core', 'rules', 'discretion'),
               trail=('probe', 'rules', 'discretion'), hour=('trail', 'rules', 'hour_rules', 'previous60'))
PATHS = ('TREND', 'TACTICAL', 'FAR')


def controls(w, p, prior, previous):
    if w == 'transfer':
        # The former study checked each complete 16-run group. Read its two rules accounts only.
        refs = cross.group(p)
        for tick in TICKS:
            record, stats = audit.read(cross.transfer.DATA / p, refs[tick-1])
            cross._minutes(record['snapshot'], cross.cohort()['verified'][p])
            yield 'rules', tick, record, stats
        return
    for tick in TICKS:
        yield 'rules', tick, *report.diagnosis.read_rules(prior, w, p, tick)
    for arm, spec, label in (('discretion', signals.joint, 'discretion'),
                             ('hour_rules', audit.hour, 'rules'), ('previous60', baseline.lab, 'trail')):
        folder = spec.ROOT / w / p
        if spec is signals.joint:
            _, proof = audit.unique_proof(folder, window=w, product=p, pins=spec.pins(),
                                          study_protocol=spec.protocol(), audit=study.old.audit_pins())
            check(len(proof['runs']) == len(spec.ARMS) * len(TICKS), 'CONTROL_GROUP')
            refs = proof['runs'][2 * spec.ARMS.index(label):][:2]
        else:
            items = baseline.runset(spec, w, p)
            refs = [items[label, t] for t in TICKS]
        for tick, item in zip(TICKS, refs, strict=True):
            record, stats = audit.read(folder, item)
            check(record['snapshot']['arm'] == label, 'CONTROL_ARM')
            if arm == 'previous60':
                expected = previous['tables'][w][str(tick)][label]['accounts'][p]
                check(audit.account(stats) == expected, 'CONTROL_60')
            else:
                expected = prior['tables'][w][str(tick)][arm]['accounts'][p]
                check(old.summarize(stats) == expected, 'CONTROL_OLD')
            yield arm, tick, record, stats


def group(w, p):
    folder = lab.ROOT / w / p
    _, proof = audit.unique_proof(folder, window=w, product=p, **lab.identity())
    check(len(proof['runs']) == len(ARMS) * len(TICKS), 'RUN_COUNT')
    items = iter(proof['runs'])
    for arm in ARMS:
        for tick in TICKS:
            record, stats = audit.read(folder, next(items))
            snap, body = record['snapshot'], record['result']['report']
            frozen = {k: v for k, v in snap.items() if k not in old.META - {'input_sha256'}}
            chosen = {AT(x['at']): {k: v for k, v in x.items() if k != 'status'} for x in body['applications']}
            check(len(chosen) == len(body['applications'])
                  and snap == lab.snapshot(frozen, body['filters'], chosen, arm, tick), 'RUN_SNAPSHOT')
            yield arm, tick, record, stats


def activity_index(root, p, manifest, events):
    """Rebuild the volume reference from the pinned full series, including warm-up bars."""
    needed = {audit.event_key(e) for e in events}
    samples = {}
    for key, pin in manifest['pins'].items():
        raw = old.direction.behavior._physical(root, p, key, pin)
        for freq in ('15m', '30m', '60m'):
            rows = raw['frequencies'][freq]['bars']
            for i, row in enumerate(rows):
                clock = key, freq, row['bar_end']
                if clock not in needed:
                    continue
                left = rows[max(0, i - 20):i]
                if len(left) < 20 or any(b['epoch'] != row['epoch'] for b in left):
                    samples[clock] = None
                    continue
                check(all(b['completed'] and b['quality'] == 'VERIFIED' and b['source'] and D(b['volume']) >= 0
                          and AT(b['bar_end']) <= AT(b['confirmed_at']) < AT(row['bar_end']) for b in left),
                      'PRIOR_20')
                samples[clock] = dict(median=str(median(D(b['volume']) for b in left)),
                                      sources=digest([b['source'] for b in left]))
    check(samples.keys() == needed, 'VOLUME_SCOPE')
    return samples


def tape(events, arm, bars, bounds, activity):
    taken, geometry = set(), {}
    count = Counter()
    for e in events:
        parent = lab.parent(e)
        key = e['contract'], e['frequency'], e['cross_at']
        view = e['evidence']
        line = view['mean']
        at = AT(e['at'])
        a, b = old.direction._bar(bars, *key[:2], at)
        check(AT(line['known_at']) <= AT(e['structure']['confirmed_at']) and line['source'] == b['source']
              == e['source'] and D(e['volume']) == D(b['volume']) and D(e['previous']) == D(a['volume']),
              'LINE_CLOCK')
        if audit.event_key(e) in bounds:
            check(line == bounds[audit.event_key(e)], 'PRIOR_LINE')
        if e['kind'] == 'CROSS':
            point = signals.common.cross_point((float(a['dif']), float(a['dea'])), float(b['dif']), float(b['dea']))
            tr = e['band']['mean_tr']
            h = D(str(point.height))
            geometry[key] = dict(height=str(h), price=str(D(b['close'])), tr=tr,
                                 verdict=signals.classify(h, D(b['close']), tr, e['rank_near']),
                                 at=e['at'], sources=[a['source'], b['source']], prior=e['band']['past'])
        check(view == signals.inspect(parent, geometry[key], activity[audit.event_key(e)], line)
              and signals.apply(parent, view, arm, taken) == e, 'SIGNAL_MISMATCH')
        count[e['path'] if e['action'] == 'OPEN' else e['reason']] += 1
    return dict(count)


def paths(body, stats):
    admitted = {(e['contract'], AT(e['at']), e['frequency'], e['side']): e['path']
                for e in body['filters'] if e['action'] == 'OPEN'}
    nets = {k: [] for k in PATHS}
    for r in stats['rounds']:
        path = admitted[r['contract'], AT(r['signal_at']), r['frequency'], r['side']]
        if r['closed']:
            nets[path].append(D(r['net']))
    check(sum(map(len, nets.values())) == stats['closed'], 'PATH_COUNT')
    return {k: report.pnl(v) for k, v in nets.items()}


def combine(groups):
    out = {}
    for key in PATHS:
        parts = [g['paths'][key] for g in groups]
        out[key] = dict(count=sum(x['count'] for x in parts), wins=sum(x['wins'] for x in parts),
                        net=str(sum(D(x['net']) for x in parts)))
    return out


def attach_round(item, body, stats):
    """Only link a position that actually exists. Keep its original trade ID even when already held."""
    row, = [e for e in body['filters'] if e['source'] == item['source'] and e['frequency'] == item['frequency']
            and e['at'] == item['at'] and e['contract'] == item['contract']]
    item.update(evidence=row.get('evidence'), rejected=row.get('rejected'), previous=row['previous'], volume=row['volume'],
                turns=row['turns'], structure=row['structure'], upper=row['facts']['upper'])
    trade = item['trade_id'] if item['filled'] else (item['held_entry'] or {}).get('trade_id')
    if not trade:
        return item
    receipt, = [r for r in stats['rounds'] if r['entry_id'] == trade]
    start, = [i for i, f in enumerate(body['native_fills']) if f['native_trade_id'] == trade]
    fills = []
    for fill in body['native_fills'][start:]:
        check(fill['contract'] == item['contract'], 'CARD_SEGMENT')
        fills.append({k: fill[k] for k in ('native_fill_at', 'modeled_fill_at', 'native_trade_id', 'role',
                                           'price', 'quantity', 'signal_bar_end')})
        if not fill['positions_after']:
            break
    check(fills[0]['role'] == 'OPEN' and not body['native_fills'][start]['positions_before']
          and receipt['closed'] == (not bool(fill['positions_after'])), 'CARD_CHAIN')
    item['round'] = dict(origin='SIGNAL' if item['filled'] else 'HELD', entry_id=trade, fills=fills,
                         closed=receipt['closed'], net=receipt['net'] if receipt['closed'] else None)
    return item


def cohort(w, p, manifest, prior, previous, registry, groups):
    from itertools import chain
    root = cross.transfer.DATA if w == 'transfer' else (
        old.direction.forward.OUTPUT if w == 'forward' else old.direction.market.directory(p))
    bars, crosses = audit.facts(p, root, manifest)
    data, meta, review, states = {}, {}, [], []
    bounds, signatures = {}, {}
    for arm, tick, record, stats in chain(controls(w, p, prior, previous), group(w, p)):
        snap, body = record['snapshot'], record['result']['report']
        report.consistent(registry, snap)
        events = body['filters']
        if arm == 'rules' and tick == 1:
            anchor, days = snap, stats['days']
        check((arm, tick) not in data and snap['arm'] == {'hour_rules': 'rules', 'previous60': 'trail'}.get(arm, arm)
              and snap['ticks'] == tick and snap['window'] == w and snap['product'] == p and stats['days'] == days
              and snap['factors'] == manifest['pins'] and snap['rank'] == manifest['rank']
              and all(snap[k] == anchor[k] for k in (*old.FIELDS, 'reference_input', 'interest'))
              and stats['audit_pins'] == study.old.audit_pins() and stats['fills'] == len(body['native_fills']),
              'COMMON_INPUTS')
        signatures[arm, tick] = snap['filters'], snap['selected'], snap['input_sha256']
        if tick == 2:
            check(signatures[arm, 1] == signatures[arm, 2], 'COST_PAIR')
        if arm == 'discretion' and tick == 1:
            for event in events:
                line = event['line']
                bounds[audit.event_key(event)] = dict(signals.joint.conservative(line), source=line['source'],
                                                       known_at=line['known_at'], pin=digest(line))
        if w == 'forward' and arm in ('rules', 'discretion', *ARMS):
            review.extend(attach_round(item, body, stats)
                          for item in cards.match(groups['blind'], arm, tick, record, stats))
        if arm in ARMS:
            if arm == 'trail':
                check(signatures[arm, tick][:2] == signatures['probe', tick][:2], 'PROTECTION_INPUTS')
            if arm == 'core' and tick == 1:
                parent = snap['parent_filters']
                activity = activity_index(root, p, manifest, events)
                if w != 'transfer':
                    check(parent == audit.dev.parent(w, p, 'price')['filters'], 'PARENT_PRICE')
            check(snap['parent_filters'] == parent == digest([lab.parent(e) for e in events])
                  and all(r['frequency'] in snap['entry'] for r in stats['rounds']), 'NEW_FILTERS')
            audit.validate_cuts(snap['prefixes'], events, anchor['prefixes'])
            info = old.check_receipts(record, stats, bars, crosses)
            info.update(holding.verify(body, bars, arm), residuals=audit.verify_residual(body, 'add'),
                        paths=paths(body, stats), input=snap['input_sha256'],
                        reasons=tape(events, arm, bars, bounds, activity) if tick == 1 else meta[arm, 1]['reasons'])
            check(info['tactical_open'] >= info['paths']['TACTICAL']['count'], 'TACTICAL_COUNT')
            meta[arm, tick] = info
            if w == 'forward':
                states.extend(dict(item, tick=tick, run_id=stats['run_id'])
                              for item in old.match(groups['holding'], arm, body, stats))
        data[arm, tick] = stats
    return data, meta, review, states


def comparison(total, control):
    result = report.compare(total, control)
    result['closed_breadth'] = total['closed_positive'] > control['closed_positive']
    result['combined'] = all(result[k] for k in ('complete', 'wins', 'net', 'closed_net', 'closed_breadth', 'drawdown'))
    return result


def cell(data, meta, expected, tick):
    out = {}
    for arm in (*BASE, *ARMS):
        if (arm, tick) not in data:
            check(arm in BASE[1:] and expected == cross.PRODUCTS, 'CELL_MISSING')
            continue
        accounts = data[arm, tick]
        total, rows = report.summarize(accounts, expected)
        item = out[arm] = dict(total=total, accounts=rows, by=report.distribution(accounts))
        if arm in ARMS:
            item['checks'] = meta[arm, tick]
            checks = list(item['checks'].values())
            item['paths'] = combine(checks)
            check(sum(D(g['net']) for g in item['paths'].values()) == D(total['closed_net'])
                  and sum(g['wins'] for g in item['paths'].values()) == total['wins'], 'PATH_CASH')
            item['flow'] = dict(sum((Counter(c['flow']) for c in checks), Counter()))
            item['counts'] = {k: sum(c[k] for c in checks) for k in checks[0]
                              if k.startswith('tactical_') or k in ('locked', 'additions', 'transfers', 'light')}
            item['compare'] = {b: dict(comparison(total, out[b]['total']),
                                       rounds=report.paired(accounts, data[b, tick])) for b in COMPARE[arm] if b in out}
    return out


def stability(tables):
    result = {}
    for arm in (*BASE, *ARMS):
        cells = [tables[w][str(t)][arm] for w in lab.first.WINDOWS for t in TICKS]

        def positive(key):
            return sorted(p for p in study.PRODUCTS if all(D(c['accounts'][p][key]) > 0 for c in cells))
        item = result[arm] = dict(closed_all=positive('closed_net'), marked_all=positive('net'))
        if arm in ARMS:
            item['combined'] = {b: sum(c['compare'][b]['combined'] for c in cells) for b in COMPARE[arm]}
            item['broad'] = sum(c['compare']['rules']['broad'] for c in cells)
    return result


def calibration(review, states, groups):
    for arm in ('rules', 'discretion', *ARMS):
        for tick in TICKS:
            entries = [e for e in review if (e['arm'], e['tick']) == (arm, tick)]
            check(sorted(e['case'] for e in entries) == [f'D{i:02}' for i in range(1, 13)], 'SHEET_SIZE')
            if arm in ARMS:
                for item in groups['holding']:
                    case = item['card']['case']
                    rows = [e for e in states if (e['arm'], e['tick'], e['case']) == (arm, tick, case)]
                    check(len(rows) <= 1, 'HOLDING_DUPLICATE')
                    if not rows:
                        states.append(dict(case=case, tick=tick, arm=arm, target=item['owner']['action'],
                                           prediction=None, reason='NO_COMPARABLE_POSITION'))
    return sorted(review + states, key=lambda e: (e['arm'], e['tick'], e['case']))


def collect(validation=None):
    lock = cross.cohort()
    pin = lab.identity()
    prior = audit.prior_study()
    previous = json.loads((baseline.lab.ROOT / ('summary-' + SENSITIVITY + '.json')).read_bytes())
    check(digest(previous) == SENSITIVITY and previous['identity'] == baseline.lab.identity(), 'SENSITIVITY')
    original, groups = old.answers.collect(old.answers.ANSWERS.read_bytes())
    check(original == prior['original'] and len(groups['blind']) == 12 and len(groups['holding']) == 2, 'SHEET')
    manifests = dict(universe=old.direction.market.evidence()[1], forward=old.direction.forward.manifests(study.PRODUCTS),
                     transfer=lock['manifests'])
    check(digest(manifests['forward']) == old.direction.forward.FACTORS_PIN, 'FORWARD')
    if validation:
        w, p = validation
        check(w in lab.WINDOWS and p in manifests[w], 'VALIDATION')
        cohort(w, p, manifests[w][p], prior, previous, {}, groups)
        print('RECEIPT_CHECK', w, p, flush=True)
        return
    tables, registry, ids = {}, {}, set()
    review, states = [], []
    for w in lab.WINDOWS:
        expected = cross.PRODUCTS if w == 'transfer' else study.PRODUCTS
        data, meta = defaultdict(dict), defaultdict(dict)
        for p in expected:
            if w == 'transfer' and p in lock['missing']:
                continue
            records, details, entries, positions = cohort(w, p, manifests[w][p], prior, previous, registry, groups)
            review.extend(entries)
            states.extend(positions)
            for key, record in records.items():
                check(record['run_id'] not in ids, 'REUSED_ACCOUNT')
                ids.add(record['run_id'])
                data[key][p] = record
            for key, detail in details.items():
                meta[key][p] = detail
            gc.collect()
            print('RECONCILED', w, p, flush=True)
        tables[w] = {str(t): cell(data, meta, expected, t) for t in TICKS}
    n = len(study.PRODUCTS) * len(lab.first.WINDOWS)
    m = len(lock['manifests'])
    count = (n + m) * len(ARMS) * len(TICKS)
    check(len(ids) == count + (n * len(BASE) + m) * len(TICKS) and lab.identity() == pin, 'MATRIX')
    return dict(identity=pin, sensitivity=SENSITIVITY, missing=lock['missing'], counts=dict(new=count, all=len(ids)),
                review=calibration(review, states, groups), original=original, tables=tables,
                stability=stability(tables), common=registry,
                audit=lab.engine.pins([__file__, cards.__file__, baseline.__file__, report.__file__,
                                       report.diagnosis.__file__, audit.__file__, old.__file__, old.direction.__file__]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', nargs=2, metavar=('WINDOW', 'PRODUCT'), help='Verify a single group without scoring')
    args = parser.parse_args()
    with localcontext() as ctx:
        ctx.prec = 28
        result = collect(args.check)
        if not args.check:
            path = lab.ROOT / ('report-' + digest(result) + '.json')
            study.old.original.seal(path, result)
            print('SEALED', result['counts'], path.name, flush=True)
