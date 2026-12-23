"""Reconcile native account receipts and sealed entry observations. No fills are synthesized here."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
import gc
import json

from app.backtest_center.codec import digest
from scripts.research import subing_quality_report as prior, subing_breakout_surge as surge
from scripts.research import subing_breakout_replay as run, subing_breakout_audit as verify_entry
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study

main, extra, audit, base = prior.main, prior.extra, prior.audit, prior.base
lab, old, causes = prior.lab, prior.old, prior.causes
CONTROL = run.BASE
INITIAL = (CONTROL, *run.ARMS)
ARMS = (*INITIAL, *surge.ARMS)
INCREMENT = {'inside': 'triple', 'route': 'start', 'brief_surge': 'skip_surge'}


def identity():
    return dict(first=run.identity(), supplement=surge.identity())


def entry(w, p):
    folder = run.ROOT / w / p
    _, proof = audit.unique_proof(folder, window=w, product=p, **run.identity())
    record, _ = audit.read(folder, proof['runs'][0])
    pin = record['snapshot']['entry_evidence']
    path = folder / ('entry-' + pin + '.json')
    check(len(pin) == 64 and all(c in '0123456789abcdef' for c in pin) and path.resolve() == path, 'ENTRY_PATH')
    data = json.loads(path.read_bytes())
    check(digest(data) == pin and data['product'] == p and data['window'] == w, 'ENTRY_PIN')
    return pin, data


def decisions(events, original, applications):
    """The parent selects one opportunity at each eligible clock. Only path and size flags can change."""
    selected, reasons = {}, Counter(approved=0, rejected=0, rerouted=0)
    for e, before in zip(events, original, strict=True):
        if before['action'] != 'OPEN':
            check(e == before, 'REVIVED')
            continue
        if e['action'] == 'SKIP':
            reasons['rejected'] += 1
            reasons[e['reason']] += 1
            continue
        at = AT(e['at'])
        check(at not in selected and e['action'] == 'OPEN' and all(e[k] == applications[at][k]
              for k in ('source', 'contract', 'side', 'frequency', 'at', 'cross_at', 'kind')), 'ENTRY_KEY')
        selected[at] = dict(applications[at], light=e['light'])
        reasons['approved'] += 1
        reasons['rerouted'] += int(e['path'] != before['path'])
    check(len(applications) == reasons['approved'] + reasons['rejected'], 'ENTRY_COUNT')
    return selected, dict(reasons)


def labels(e, facts):
    """Overlapping descriptions of closed control rounds. Never used in admission."""
    triple = e['impulse']
    band = 'three' if triple else 'two' if D(e['volume']) >= 2 * D(e['previous']) else 'small'
    yield band
    path = e['path']
    yield path + '_' + band
    for name in ('clock', 'interest'):
        state = {True: 'yes', False: 'no', None: 'unknown'}[facts[name]]
        yield name + '_' + state
        yield ('triple_' if triple else 'below_') + name + '_' + state
    if not triple:
        yield 'inner_' + {True: 'yes', False: 'no', None: 'unknown'}[facts['inner']]
    if path == 'TACTICAL':
        yield 'lower_' + {True: 'yes', False: 'no', None: 'unknown'}[facts['lower']]
    if path == 'TREND':
        for flag in ('swing', 'turn', 'day'):
            yield flag + ('_yes' if facts[flag] else '_no')
        if run.signals.launch(facts):
            yield 'start'
        else:
            yield 'nonstart'
            yield 'can_route' if run.signals.short_eligible(e) else 'no_route'


def slices(bars, original, proofs, stats):
    selected = {(e['contract'], AT(e['at']), e['side']): (e, proof['facts'])
                for e, proof in zip((e for e in original if e['action'] == 'OPEN'), proofs, strict=True)}
    outcomes = causes.outcomes
    following = outcomes._successors(bars, {(k[0], '60m') for k in selected})
    result = []
    for r in stats['rounds']:
        if r['closed']:
            e, facts = selected[r['contract'], AT(r['signal_at']), r['side']]
            state = outcomes._classify(bars, following, e)[1]
            result.append(dict(groups=list(labels(e, facts)), path=e['path'], state=state, net=r['net'],
                               contract=r['contract'], at=e['at'], side=e['side']))
    return result


def aggregate(parts, total, held):
    groups = defaultdict(list)
    for p, rows in parts.items():
        for row in rows:
            for k in ['all', *row['groups']]:
                groups[k].append((p, row['state'], D(row['net'])))
    result = {}
    for k, rows in groups.items():
        values = [n for _, _, n in rows]
        stable = [n for _, s, n in rows if s == 'held']
        amounts = defaultdict(D)
        for p, _, n in rows:
            amounts[p] += n
        result[k] = dict(base.pnl(values), held=base.pnl(stable), unknown=sum(s == 'unknown' for _, s, _ in rows),
                         positive=sum(n > 0 for n in amounts.values()), active=len(amounts),
                         without_trade=str(sum(values)-max(values)), without_best=str(sum(values)-max(amounts.values())))
    for group, expected in [(result.get('all', base.pnl([])), total),
                            (result.get('all', {}).get('held', base.pnl([])), held)]:
        check(group['count'] == expected['closed'] and group['wins'] == expected['wins']
              and D(group['net']) == D(expected.get('closed_net', expected['net'])), 'BREAKOUT_SUM')
    return result


def records(w, p):
    specs = ((run.control, (CONTROL,)), (run, run.ARMS), (surge, surge.ARMS))
    for spec, arms in specs:
        folder = spec.ROOT / w / p
        _, proof = audit.unique_proof(folder, window=w, product=p, **spec.identity())
        check(folder.resolve() == folder and len(proof['runs']) == len(arms) * len(TICKS), 'BREAKOUT_GROUP')
        items = iter(proof['runs'])
        for arm in arms:
            for tick in TICKS:
                record, stats = audit.read(folder, next(items))
                snap = record['snapshot']
                check(snap['arm'] == arm and snap['ticks'] == tick and snap['product'] == p and snap['window'] == w
                      and stats['audit_pins'] == study.old.audit_pins(), 'BREAKOUT_RUN')
                yield arm, tick, record, stats


def verify_surge(original, revised, proofs, arm):
    """Independently verify the post-hoc arms. Missing OI cannot stand for a non-increase."""
    observations = iter(proofs)
    for e, new in zip(original, revised, strict=True):
        if e['action'] != 'OPEN':
            check(e == new, 'SURGE_INACTIVE')
            continue
        interest = next(observations)['facts']['interest']
        triple = D(e['volume']) >= D(e['previous']) * 3
        if not triple or not (interest is False if arm == 'unbacked' else e['path'] == 'TREND'):
            check(new == e, 'SURGE_OUTSIDE_SCOPE')
        elif arm == 'brief_surge' and run.signals.short_eligible(e):
            check(new == dict(e, path='TACTICAL', light=True), 'SURGE_TRIAL')
        else:
            reason = 'SURGE_NOT_BACKED' if arm == 'unbacked' else 'TREND_SURGE'
            check(new == dict(e, path='BLOCK', light=False, action='SKIP', reason=reason, rejected=[reason]),
                  'SURGE_BLOCK')
    check(next(observations, None) is None, 'SURGE_UNUSED')


def missing_oi(events, proofs, stats):
    passed = {(e['contract'], AT(e['at']), e['side']) for e in events if e['action'] == 'OPEN' and e['impulse']}
    unknown = {(p['contract'], AT(p['at']), p['side']) for p in proofs if p['facts']['interest'] is None}
    rounds = [r for r in stats['rounds'] if (r['contract'], AT(r['signal_at']), r['side']) in passed & unknown]
    return dict(missing_oi=len(passed & unknown), missing_oi_opened=len(rounds),
                missing_oi_closed=sum(r['closed'] for r in rounds))


def cohort(w, p, manifest, parent, registry, lock, groups):
    root = lab.cross.transfer.DATA if w == 'transfer' else (
        old.direction.forward.OUTPUT if w == 'forward' else old.direction.market.directory(p))
    bars, crosses = audit.facts(p, root, manifest)
    extended = prior.expanded_daily(bars, manifest, root, p)
    anchors, signatures = {}, {}
    pin, features = entry(w, p)
    proofs = features['rows']
    for arm, tick, record, stats in records(w, p):
        snap, body = record['snapshot'], record['result']['report']
        events = body['filters']
        chosen = {AT(a['at']): {k: v for k, v in a.items() if k != 'status'} for a in body['applications']}
        base.consistent(registry, snap)
        check(snap['rank'] == manifest['rank'] and snap['factors'] == manifest['pins']
              and snap['entry'] == ['60m'] and stats['fills'] == len(body['native_fills'])
              and len(chosen) == len(body['applications']) and snap['selected'] == digest(list(chosen.values()))
              and snap['filters'] == digest(events)
              and signatures.setdefault(arm, snap['input_sha256']) == snap['input_sha256'], 'BREAKOUT_LINEAGE')
        if w == 'transfer':
            lab.cross._minutes(snap, lock['verified'][p])
            check(stats['days'] == lab.cross.transfer.DAYS, 'TRANSFER_DAYS')
        if arm == CONTROL:
            ref = parent['tables'][w][str(tick)][CONTROL]
            check(ref['accounts'][p] == audit.account(stats) and ref['checks'][p]['input'] == snap['input_sha256']
                  and ref['checks'][p]['audit_sha256'] == digest(stats)
                  and ref['checks'][p]['result_sha256'] == record['result_sha256'],
                  'BREAKOUT_ANCHOR')
            anchors[tick] = snap
            if tick == 1:
                original, days, initial = events, stats['days'], chosen
                audit.validate_cuts(features['prefixes'], proofs, snap['prefixes'])
                parts = {key: old.direction.behavior._physical(root, p, key, uid)
                         for key, uid in manifest['pins'].items()}
                verify_entry.verify(parts, snap, original, proofs)
                del parts
            check(events == original, 'ANCHOR_SIGNAL')
        else:
            transform = surge.transform if arm in surge.ARMS else run.signals.transform
            snapshot = surge.snapshot if arm in surge.ARMS else run.snapshot
            expected, cuts = transform(original, proofs, anchors[tick]['prefixes'], arm)
            check(events == expected and snap == snapshot(anchors[tick], arm, events, cuts, pin, chosen, tick),
                  'BREAKOUT_REPLAY')
        if arm in surge.ARMS:
            verify_surge(original, events, proofs, arm)
        wanted, metrics = decisions(events, original, initial)
        if arm == 'unbacked':
            metrics.update(missing_oi(events, proofs, stats))
        check(chosen == wanted, 'BREAKOUT_SELECTION')
        check(stats['days'] == days, 'DAY_COUNT')
        audit.validate_cuts(snap['prefixes'], events, anchors[1]['prefixes'])
        counts = main.review(body, 'trend_local', bars, p)
        check(not main.receipts._early(body, bars) and not (counts.keys() & {'early', 'floor', 'exit_signal'})
              and not counts.get('transfer_TREND'), 'BREAKOUT_HANDOVER')
        info = old.check_receipts(record, stats, bars, crosses)
        floors, restores = main.receipts._management(body, 'rules', bars)
        adds = main.receipts._adds(body, 'rules', bars, snap['files'])
        check(not floors and restores <= info['additions'] <= adds['add_approved']
              and info['openings'] == len(stats['rounds']), 'BREAKOUT_ADDS')
        acts = extra.verify(body, CONTROL, extended)
        info.update(main.prior.holding.verify(body, bars, arm), residuals=audit.verify_residual(body, 'add'),
                    paths=main.prior.paths(body, stats), counts=counts, effects=acts, signals=metrics,
                    causes=causes.measure(bars, record, stats), evidence=pin,
                    input=snap['input_sha256'], result_sha256=record['result_sha256'], audit_sha256=digest(stats))
        if arm == CONTROL:
            info['diagnostics'] = slices(bars, original, proofs, stats)
        check(not info['locked'], 'UNEXPECTED_LOCK')
        cards = []
        if w == 'forward':
            covered = [c for c in groups['blind'] if c['card']['frequency'] == '60m']
            cards = main.prior.cards.match(covered, arm, tick, record, stats)
            cards.extend(dict(r, tick=tick, run_id=stats['run_id']) for r in old.match(groups['holding'], arm, body, stats))
        yield arm, tick, stats, info, cards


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
                                 causes=causes.combine([i['causes'] for i in parts]),
                                 without_trade=str(sum(nets)-max(nets)) if nets else None,
                                 positive=sorted(p for p, a in accounts.items() if D(a['closed_net']) > 0))
        for k in ('flow', 'effects', 'counts', 'signals', 'checks'):
            counter = Counter()
            for item in parts:
                counter.update(item[k])
            data[k if k != 'checks' else 'add_checks'] = dict(counter)
        data['checks'] = {p: {k: v for k, v in info.items() if k != 'causes'} for p, info in by_product.items()}
        for path, stats in paths.items():
            values = {p: D(r['paths'][path]['net']) for p, r in by_product.items()}
            stats.update(positive=sorted(p for p in values if values[p] > 0),
                         without_best=str(sum(values.values())-max(values.values())))
        if arm == CONTROL:
            data['slices'] = aggregate({p: i['diagnostics'] for p, i in by_product.items()}, total,
                                       data['causes']['all']['total'])
            check(total == control['total'] and data['causes'] == control['causes']
                  and accounts == control['accounts'], 'BREAKOUT_TOTAL')
        else:
            metrics = main.prior.comparison(total, table[CONTROL]['total'])
            fields = ('complete', 'wins', 'net', 'closed_net', 'closed_breadth', 'drawdown', 'combined')
            data['compare'] = dict({k: metrics[k] for k in fields}, rounds=base.paired(results, records[CONTROL, t]))
            if arm in INCREMENT:
                reference = INCREMENT[arm]
                data['increment'] = dict(reference=reference, rounds=base.paired(results, records[reference, t]))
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
                  'BREAKOUT_CARDS')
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
    parent, archive, fields, lock = run.parent(), surge.parent(), identity(), lab.cross.cohort()
    _, groups = old.answers.collect(old.answers.ANSWERS.read_bytes())
    check(len(groups['blind']) == 12 and len(groups['holding']) == 2, 'SHEET')
    manifests = dict(universe=old.direction.market.evidence()[1], forward=old.direction.forward.manifests(study.PRODUCTS),
                     transfer=lock['manifests'])
    check(digest(manifests['forward']) == old.direction.forward.FACTORS_PIN, 'FORWARD')
    if validation:
        w, p = validation
        check(w in manifests and p in manifests[w], 'VALIDATION')
        for arm, t, *_ in cohort(w, p, manifests[w][p], parent, {}, lock, groups):
            print('CHECKED', w, p, arm, t, flush=True)
        return
    tables, ids, registry, cards = {}, set(), {}, []
    for w in lab.WINDOWS:
        products = lab.cross.PRODUCTS if w == 'transfer' else study.PRODUCTS
        records_by_arm, checks = defaultdict(dict), defaultdict(dict)
        for p in products:
            if w == 'transfer' and p in lock['missing']:
                continue
            for arm, t, stats, info, sheet in cohort(w, p, manifests[w][p], parent, registry, lock, groups):
                check(stats['run_id'] not in ids, 'DUPLICATE_ACCOUNT')
                ids.add(stats['run_id'])
                records_by_arm[arm, t][p], checks[arm, t][p] = stats, info
                cards.extend(sheet)
            gc.collect()
            print('RECONCILED', w, p, flush=True)
        tables[w] = {str(t): cell(records_by_arm, checks, products, t, parent['tables'][w][str(t)][CONTROL])
                     for t in TICKS}
        for t in TICKS:
            first = {a: tables[w][str(t)][a] for a in INITIAL}
            check(digest(first) == digest(archive['tables'][w][str(t)]), 'SURGE_PRIOR_CHANGED')
    sheet = calibration(cards, groups)
    check([r for r in sheet if r['arm'] in INITIAL] == archive['review'], 'SURGE_CASES')
    check([r for r in sheet if r['arm'] == CONTROL] == [r for r in parent['review'] if r['arm'] == CONTROL]
          and digest(parent['missing']) == digest(lock['missing']), 'ENTRY_CASES')
    size = (len(study.PRODUCTS) * len(lab.first.WINDOWS) + len(lock['manifests'])) * len(TICKS)
    check(len(ids) == size * len(ARMS) and fields == identity(), 'DENOMINATOR')
    return dict(identity=fields, tables=tables, stability=stability(tables), common=registry, missing=lock['missing'],
                review=sheet, counts=dict(new=size*(len(ARMS)-1), all=len(ids), control=size,
                                          supplement=size*len(surge.ARMS)),
                audit=run.engine.pins([__file__, main.__file__, main.prior.__file__, base.__file__, old.__file__,
                                       audit.__file__, extra.__file__, verify_entry.__file__, causes.__file__, main.receipts.__file__,
                                       prior.__file__, main.prior.cards.__file__, causes.outcomes.__file__]))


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
