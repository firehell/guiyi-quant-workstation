"""Reconcile sealed native 60m accounts. Retrospective groups never feed the manager."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
import gc

from app.backtest_center.codec import digest
from scripts.research import subing_carry_report as main, subing_quality_replay as run
from scripts.research import subing_quality_audit as extra, subing_quality_cohort as focus
from scripts.research import subing_quality_extension as extension, subing_quality_timing as timing
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study

audit, base, lab, old, causes = main.audit, main.base, main.lab, main.old, main.causes
CONTROL = run.prior.ARM
ARMS = (CONTROL, *run.ARMS, *extension.ARMS, *timing.ARMS)


def identity():
    return dict(main=run.identity(), extension=extension.identity(), timing=timing.identity())


def expanded_daily(bars, manifest, root, p):
    """The first owned daily close can depend on two warm-up closes. Supply only its verified predecessors."""
    expanded = dict(bars)
    for key, pin in manifest['pins'].items():
        series = old.direction.behavior._physical(root, p, key, pin)['frequencies']['1d']['bars']
        for prev, cur in zip(series, series[1:]):
            k = key, '1d', AT(cur['bar_end'])
            if k in bars:
                check(bars[k] == (prev, cur), 'DAILY_DRIFT')
            else:
                check(cur['phase'] != 'OWNED' and AT(prev['bar_end']) < k[-1], 'DAILY_PREFIX')
                expanded[k] = prev, cur
    return expanded


def records(w, p):
    specs = ((run.prior, (CONTROL,)), (run, run.ARMS), (extension, extension.ARMS), (timing, timing.ARMS))
    for spec, arms in specs:
        folder = spec.ROOT / w / p
        _, proof = audit.unique_proof(folder, window=w, product=p, **spec.identity())
        check(folder.resolve() == folder and len(proof['runs']) == len(arms) * len(TICKS), 'QUALITY_GROUP')
        items = iter(proof['runs'])
        for arm in arms:
            for tick in TICKS:
                record, stats = audit.read(folder, next(items))
                snap = record['snapshot']
                check(snap['arm'] == arm and snap['ticks'] == tick and snap['product'] == p and snap['window'] == w
                      and stats['audit_pins'] == study.old.audit_pins(), 'QUALITY_RUN')
                yield arm, tick, record, stats


def buckets(arm, events, stats):
    """Count vetoed candidate signals and actual settled exposure separately."""
    picked = {(e['contract'], AT(e['at']), e['side']): e for e in events if e['action'] == 'OPEN'}
    passed = [e for e in events if e['action'] == 'OPEN']
    check(len(passed) == len(picked), 'OPEN_DUPLICATE')
    veto = sum(e['reason'] in run.signals.BLOCK.values() for e in events)
    metrics = dict(approved=len(passed), veto=veto, quick_selected=sum(e['quick'] for e in passed),
                   light_selected=sum(e['light'] for e in passed))
    results = defaultdict(list)
    for r in stats['rounds']:
        e = picked[r['contract'], AT(r['signal_at']), r['side']]
        check(e['frequency'] == r['frequency'] == '60m' and (not e['light'] or r['quantity'] == 1)
              and (not e['quick'] or arm == 'quick' and e['path'] == 'TACTICAL'), 'QUALITY_OPEN')
        if not r['closed']:
            continue
        e = dict(e, quick=False)  # The entry diagnostics use the pre-exit candidate.
        key = ('clear' if e['evidence']['space'] == 'CLEAR' else
               'limited' if run.signals.revise(e, 'room')['action'] == 'SKIP' else 'known_room')
        results[key].append(D(r['net']))
        key = 'range_blocked' if run.signals.revise(e, 'range')['action'] == 'SKIP' else 'range_pass'
        results[key].append(D(r['net']))
        if e['path'] == 'TREND' and D(e['facts']['gap']) > D(e['band']['mean_tr']):
            results['extended_trend'].append(D(r['net']))
    return metrics, {k: base.pnl(v) for k, v in results.items()}


def cohort(w, p, manifest, parent, registry, lock, groups, archive):
    root = lab.cross.transfer.DATA if w == 'transfer' else (
        old.direction.forward.OUTPUT if w == 'forward' else old.direction.market.directory(p))
    bars, crosses = audit.facts(p, root, manifest)
    extended = expanded_daily(bars, manifest, root, p)
    anchors, paired, signatures, keys = {}, {}, {}, {}
    for arm, tick, record, stats in records(w, p):
        snap, body = record['snapshot'], record['result']['report']
        events = body['filters']
        chosen = {AT(a['at']): {k: v for k, v in a.items() if k != 'status'} for a in body['applications']}
        base.consistent(registry, snap)
        check(snap['rank'] == manifest['rank'] and snap['factors'] == manifest['pins']
              and snap['entry'] == ['60m'] and stats['fills'] == len(body['native_fills'])
              and len(chosen) == len(body['applications']) and snap['selected'] == digest(list(chosen.values()))
              and snap['filters'] == digest(events)
              and signatures.setdefault(arm, snap['input_sha256']) == snap['input_sha256'], 'QUALITY_LINEAGE')
        if w == 'transfer':
            lab.cross._minutes(snap, lock['verified'][p])
            check(stats['days'] == lab.cross.transfer.DAYS, 'TRANSFER_DAYS')
        if arm == CONTROL:
            ref = parent['tables'][w][str(tick)][CONTROL]
            check(ref['accounts'][p] == audit.account(stats) and ref['checks'][p]['input'] == snap['input_sha256']
                  and ref['checks'][p]['audit_sha256'] == digest(stats)
                  and ref['checks'][p]['result_sha256'] == record['result_sha256'],
                  'QUALITY_ANCHOR')
            anchors[tick] = snap
            if tick == 1:
                original, days = events, stats['days']
            check(events == original, 'ANCHOR_SIGNAL')
        elif arm in timing.ARMS:
            check(events == original and snap == timing.snapshot(anchors[tick], arm, original, chosen, tick, archive),
                  'QUALITY_TIMING_REPLAY')
        elif arm in extension.ARMS:
            check(events == original and snap == extension.snapshot(anchors[tick], arm, original, chosen, tick),
                  'QUALITY_FAR_REPLAY')
        else:
            expected, cuts = run.signals.transform(original, arm, anchors[tick]['prefixes'])
            frozen = run.freeze(anchors[tick], arm, expected, cuts)
            check(events == expected and snap == run.snapshot(frozen, chosen, tick, anchors[tick]), 'QUALITY_REPLAY')
        check(stats['days'] == days, 'DAY_COUNT')
        audit.validate_cuts(snap['prefixes'], events, anchors[1]['prefixes'])
        counts = main.review(body, arm, bars, p)
        check(not main.receipts._early(body, bars) and not (counts.keys() & {'early', 'floor', 'exit_signal'})
              and (arm == 'handover' or not counts.get('transfer_TREND')), 'QUALITY_HANDOVER')
        info = old.check_receipts(record, stats, bars, crosses)
        floors, restores = main.receipts._management(body, 'rules', bars)
        adds = main.receipts._adds(body, 'rules', bars, snap['files'])
        check(not floors and restores <= info['additions'] <= adds['add_approved']
              and info['openings'] == len(stats['rounds']), 'QUALITY_ADDS')
        acts = extra.verify(body, arm, extended)
        metrics, slices = buckets(arm, events, stats)
        held = set()
        measured = causes.measure(bars, record, stats, keys=held)
        observed = main.index(body, stats, held)
        if arm == CONTROL:
            paired[tick] = observed
            keys[tick] = focus.positive(bars, body, stats, observed, measured)
        fixed = focus.compare(keys[tick], paired[tick], observed, body, stats)
        info.update(main.prior.holding.verify(body, bars, arm), residuals=audit.verify_residual(body, 'add'),
                    paths=main.prior.paths(body, stats), counts=counts, effects=acts, signals=metrics,
                    causes=measured, slices=slices, fixed=fixed, matched=main.paired(paired[tick], observed),
                    input=snap['input_sha256'], result_sha256=record['result_sha256'], audit_sha256=digest(stats))
        check(not info['locked'], 'UNEXPECTED_LOCK')
        cards = []
        if w == 'forward':
            covered = [c for c in groups['blind'] if c['card']['frequency'] == '60m']
            cards = main.prior.cards.match(covered, arm, tick, record, stats)
            cards.extend(dict(r, tick=tick, run_id=stats['run_id']) for r in old.match(groups['holding'], arm, body, stats))
        yield arm, tick, stats, info, cards


def pool(rows):
    check(rows and all(r.keys() == rows[0].keys() for r in rows), 'QUALITY_FIXED_KEYS')
    return {k: str(sum((D(r[k]) for r in rows), D(0))) if k == 'net' or k.endswith('_net')
            else sum(r[k] for r in rows) for k in rows[0]}


def cell(records, checks, expected, t, control):
    table = {}
    for arm in ARMS:
        results, by_product = records[arm, t], checks[arm, t]
        check(results.keys() == records[CONTROL, t].keys() == by_product.keys(), 'GROUP_KEYS')
        total, accounts = base.summarize(results, expected)
        parts = list(by_product.values())
        paths = main.prior.combine(parts)
        nets = [D(r['net']) for a in results.values() for r in a['rounds'] if r['closed']]
        check(sum(nets) == D(total['closed_net']) == sum(D(r['net']) for r in paths.values())
              and sum(r['count'] for r in paths.values()) == total['closed']
              and sum(v['wins'] for v in paths.values()) == total['wins'], 'GROUP_NET')
        data = table[arm] = dict(total=total, accounts=accounts, paths=paths,
                                 matched=main.merge_pairs(parts), causes=causes.combine([i['causes'] for i in parts]),
                                 without_trade=str(sum(nets)-max(nets)) if nets else None,
                                 positive=sorted(p for p, a in accounts.items() if D(a['closed_net']) > 0))
        for k in ('flow', 'effects', 'counts', 'signals', 'checks'):
            counter = Counter()
            for item in parts:
                counter.update(item[k])
            data[k if k != 'checks' else 'add_checks'] = dict(counter)
        data['checks'] = {p: {k: v for k, v in info.items() if k != 'causes'} for p, info in by_product.items()}
        fixed = data['fixed'] = pool([r['fixed'] for r in parts])
        mark = control['causes']['all']['third_mark']['positive']
        check(all(fixed[k] == mark[k] for k in ('wins', 'losses', 'flat'))
              and fixed['matched'] + fixed['different'] + fixed['missing'] == mark['closed'] == fixed['count']
              and fixed['matched_losses'] + fixed['different_losses'] + fixed['missing_losses'] == mark['losses']
              and fixed['fixed'] <= fixed['matched_losses'] and fixed['lost'] <= fixed['matched_wins'],
              'QUALITY_FIXED_SUM')
        data['slices'] = {}
        for name in ('clear', 'limited', 'known_room', 'range_blocked', 'range_pass', 'extended_trend'):
            rows = [r['slices'][name] for r in parts if name in r['slices']]
            data['slices'][name] = dict(count=sum(r['count'] for r in rows), wins=sum(r['wins'] for r in rows),
                                        net=str(sum((D(r['net']) for r in rows), D(0))))
        for names in (('clear', 'limited', 'known_room'), ('range_blocked', 'range_pass')):
            group = [data['slices'][k] for k in names]
            check(sum(v['count'] for v in group) == total['closed'] and sum(v['wins'] for v in group) == total['wins']
                  and sum(D(v['net']) for v in group) == D(total['closed_net']), 'SLICE_BALANCE')
        for path, stats in paths.items():
            values = {p: D(r['paths'][path]['net']) for p, r in by_product.items()}
            stats.update(positive=sorted(p for p in values if values[p] > 0),
                         without_best=str(sum(values.values())-max(values.values())))
        if arm == CONTROL:
            check(total == control['total'] and data['causes'] == control['causes']
                  and accounts == control['accounts'], 'QUALITY_TOTAL')
        else:
            metrics = main.prior.comparison(total, table[CONTROL]['total'])
            fields = ('complete', 'wins', 'net', 'closed_net', 'closed_breadth', 'drawdown', 'combined')
            data['compare'] = dict({k: metrics[k] for k in fields}, rounds=base.paired(results, records[CONTROL, t]))
            paired = data['matched']['all']
            common = paired['count'] + paired['different']
            check(common + paired['removed'] == control['causes']['all']['total']['closed']
                  and common + paired['added'] == data['causes']['all']['total']['closed'], 'PAIR_TOTAL')
    return table


def stability(tables):
    result = {}
    for arm in ARMS:
        rows = [tables[w][str(t)][arm] for w in lab.first.WINDOWS for t in TICKS]
        result[arm] = dict(positive=sorted(set.intersection(*(set(r['positive']) for r in rows))),
                           path_positive={k: sorted(set.intersection(*(set(r['paths'][k]['positive']) for r in rows)))
                                          for k in causes.PATHS},
                           combined=sum(r['compare']['combined'] for r in rows) if arm != CONTROL else None,
                           profitable=sum(D(r['total']['closed_net']) > 0 for r in rows),
                           without_best=sum(D(r['total']['closed_without_best']) > 0 for r in rows),
                           without_trade=sum(r['without_trade'] is not None and D(r['without_trade']) > 0 for r in rows))
    return result


def calibration(cards, groups):
    """Only compare chart prefixes covered by the 60m setup. Missing positions cannot receive credit."""
    for arm in ARMS:
        for t in TICKS:
            rows = [r for r in cards if (r['arm'], r['tick']) == (arm, t)]
            check(sorted(r['case'] for r in rows if r['case'].startswith('D')) == ['D05', 'D06', 'D11', 'D12'],
                  'QUALITY_CARDS')
            for r in rows:
                check(not r['case'].startswith('D') or r['frequency'] == '60m', 'OTHER_PERIOD')
                r['applicable'] = True
            for item in groups['holding']:
                code = item['card']['case']
                hits = [r for r in rows if r['case'] == code]
                check(len(hits) <= 1, 'DUPLICATE_H')
                if not hits:
                    cards.append(dict(case=code, arm=arm, tick=t, target=item['owner']['action'],
                                      prediction=None, reason='NO_COMPARABLE_POSITION', applicable=False))
    return sorted(cards, key=lambda r: (r['arm'], r['tick'], r['case']))


def collect(validation=None):
    parent, fields, lock = run.parent(), identity(), lab.cross.cohort()
    archive = timing.parent()
    _, groups = old.answers.collect(old.answers.ANSWERS.read_bytes())
    check(len(groups['blind']) == 12 and len(groups['holding']) == 2, 'SHEET')
    manifests = dict(universe=old.direction.market.evidence()[1], forward=old.direction.forward.manifests(study.PRODUCTS),
                     transfer=lock['manifests'])
    check(digest(manifests['forward']) == old.direction.forward.FACTORS_PIN, 'FORWARD')
    if validation:
        w, p = validation
        check(w in manifests and p in manifests[w], 'VALIDATION')
        for arm, t, *_ in cohort(w, p, manifests[w][p], parent, {}, lock, groups, archive):
            print('CHECKED', w, p, arm, t, flush=True)
        return
    tables, ids, registry, cards = {}, set(), {}, []
    for w in lab.WINDOWS:
        products = lab.cross.PRODUCTS if w == 'transfer' else study.PRODUCTS
        records_by_arm, checks = defaultdict(dict), defaultdict(dict)
        for p in products:
            if w == 'transfer' and p in lock['missing']:
                continue
            for arm, t, stats, info, sheet in cohort(w, p, manifests[w][p], parent, registry, lock, groups, archive):
                check(stats['run_id'] not in ids, 'DUPLICATE_ACCOUNT')
                ids.add(stats['run_id'])
                records_by_arm[arm, t][p], checks[arm, t][p] = stats, info
                cards.extend(sheet)
            gc.collect()
            print('RECONCILED', w, p, flush=True)
        tables[w] = {str(t): cell(records_by_arm, checks, products, t, parent['tables'][w][str(t)][CONTROL])
                     for t in TICKS}
        for t in TICKS:
            for arm, old_cell in archive['tables'][w][str(t)].items():
                check(digest(old_cell) == digest(tables[w][str(t)][arm]), 'TIMING_ORIGINAL_CHANGED')
    sheet = calibration(cards, groups)
    check(digest([r for r in sheet if r['arm'] not in timing.ARMS]) == digest(archive['review'])
          and digest(archive['missing']) == digest(lock['missing']), 'TIMING_CASES')
    size = (len(study.PRODUCTS) * len(lab.first.WINDOWS) + len(lock['manifests'])) * len(TICKS)
    check(len(ids) == size * len(ARMS) and fields == identity(), 'DENOMINATOR')
    return dict(identity=fields, tables=tables, stability=stability(tables), common=registry, missing=lock['missing'],
                review=sheet, counts=dict(new=size*(len(ARMS)-1), all=len(ids), supplement=size*len(extension.ARMS),
                                          timing=size*len(timing.ARMS)),
                audit=run.engine.pins([__file__, main.__file__, main.prior.__file__, base.__file__, old.__file__,
                                       audit.__file__, extra.__file__, focus.__file__, causes.__file__, main.receipts.__file__,
                                       main.prior.cards.__file__, causes.outcomes.__file__]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', nargs=2, metavar=('WINDOW', 'PRODUCT'))
    with localcontext() as ctx:
        ctx.prec = 28
        result = collect(parser.parse_args().check)
        if result:
            path = run.ROOT / ('report-' + digest(result) + '.json')
            study.old.original.seal(path, result)
            print('SEALED', result['counts'], path.name, flush=True)
