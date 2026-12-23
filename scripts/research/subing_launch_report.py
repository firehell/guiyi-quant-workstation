"""Native results and strictly retrospective breakout attribution. No order generation."""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
import gc
from types import SimpleNamespace

from app.backtest_center.codec import digest
from scripts.research import subing_four_report as prior
from scripts.research import subing_launch_replay as run, subing_launch_outcomes as outcomes
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study

signals, lab, old, audit = run.signals, run.lab, prior.old, prior.audit
ARMS = ('probe', *run.ARMS)


def source_proofs(root, p, manifest, original):
    """Rebuild swing clocks, ten-point slopes and daily alignment directly from the archived bars."""
    by_leg = defaultdict(list)
    for e in original:
        by_leg[e['contract']].append(e)
    proofs, delayed = {}, {}
    for key, events in by_leg.items():
        raw = old.direction.behavior._physical(root, p, key, manifest['pins'][key])
        data = {f: item['bars'] for f, item in raw['frequencies'].items()}
        part = SimpleNamespace(data=data, item=raw, contract=key, product=p,
                               ends={f: [AT(r['bar_end']) for r in rows] for f, rows in data.items()})
        daily = signals.daily_index(data['1d'])
        for f in outcomes.PERIODS:
            rows = [e for e in events if e['frequency'] == f]
            if not any(e['action'] == 'OPEN' for e in rows):
                continue
            points = {AT(m['bar_end']): m for m in signals.common.dynamic.analyze(data[f])}
            indexed = {}
            for e in rows:
                row = e
                if e['action'] == 'OPEN':
                    facts = signals.observe(part, e, points, daily)
                    proofs[audit.event_key(e)] = facts
                    row = signals.apply(e, facts, 'confirm')
                indexed[e['at']] = row
            for anchor, now in signals.candidates(part, f, points, indexed):
                k = audit.event_key(now)
                check(k not in delayed, 'MULTIPLE_B3')
                delayed[k] = anchor, now
    return proofs, delayed


def verify_b3(event, anchor, now):
    check(all(now[k] == event[k] for k in now if k != 'reason')
          and len(event['launch_sources']) == len(set(event['launch_sources'])) == 4
          and AT(anchor['at']) < AT(event['at']) <= AT(event['structure']['confirmed_at'])
          and event['launch_sources'][0] == anchor['source'] and event['launch_sources'][-1] == event['source']
          and event['launch_origin'] == anchor['at'] and event['cross_at'] == anchor['cross_at']
          and event['kind'] == 'BREAK' and event['age'] == 3, 'B3_PROOF')
    evidence = event['evidence']
    mean = evidence['mean']
    check(AT(mean['known_at']) <= AT(event['structure']['confirmed_at']) and mean['source'] == event['source']
          and evidence['edge'] == anchor['evidence']['edge'] and evidence['held_three']
          and evidence['geometry'] == anchor['evidence']['geometry'], 'B3_MEAN')
    check((event['action'] == 'OPEN') == (not event['rejected']) == event['light']
          and (event['path'] == 'TACTICAL') == (event['action'] == 'OPEN'), 'B3_ACTION')
    if event['action'] == 'OPEN':
        facts = event['facts']
        day = facts['upper']['1d']
        check(event['aligned'] and facts['local'] == 'ALIGNED' and mean['side'] is True
              and mean['opening_known'] and (not mean['chase'] or mean['minutes'] >= 20 and mean['stable'])
              and event['opening'] == 'P17_RANGE_EXIT_CONFIRMED' and D(event['volume']) > 0
              and all(facts['upper'].values()) and (day['same_side'] or day['against']) and not day['weakening']
              and not evidence['confirmed'] and evidence['space'] in ('SHORT', 'FULL', 'CLEAR')
              and facts['supports']['midpoint'] is True and D(facts['gap']) >= D(event['band']['tick']), 'B3_RISK')


def verify_stream(arm, rows, original, proofs, pending):
    indexed = {audit.event_key(e): e for e in original}
    by_time = {audit.event_key(e): e for e in rows}
    later = pending if arm == 'confirm' else {}
    check(len(indexed) == len(original) and len(by_time) == len(rows)
          and by_time.keys() == indexed.keys() | later.keys(), 'EVENT_COVERAGE')
    for k, e in by_time.items():
        if k in later:
            verify_b3(e, *later[k])
        else:
            source = indexed[k]
            check(e == (signals.apply(source, proofs[k], arm) if k in proofs else source), 'BRANCH')
    accepted = [(e['contract'], e['frequency'], e['cross_at']) for e in rows if e['action'] == 'OPEN']
    check(len(accepted) == len(set(accepted)), 'REUSED_CROSS')


def joined(cases, arm, t, record, stats):
    body = record['result']['report']
    rows = prior.cards.match(cases, arm, t, record, stats)
    for row in rows:
        anchor, = [e for e in body['filters'] if audit.event_key(e) == audit.event_key(row)]
        row['launch'] = anchor.get('launch')
        subsequent = [e for e in body['filters'] if e.get('launch_origin') == row['at']
                      and e['contract'] == row['contract'] and e['frequency'] == row['frequency']]
        check(len(subsequent) <= 1, 'SECOND_ATTEMPT')
        if subsequent:
            event, = subsequent
            apps = [a for a in body['applications'] if audit.event_key(a) == audit.event_key(event)]
            app = apps[0] if apps else None
            outcome = prior.cards._opening(body, stats['rounds'], event, app, record['run_id'])
            row['later'] = dict(at=event['at'], action=event['action'], reason=event['reason'], selected=bool(app),
                                status=app['status'] if app else None, **outcome)
    return rows


def records(w, p):
    for spec, arms in ((lab, ('probe',)), (run, run.ARMS)):
        folder = spec.ROOT / w / p
        _, proof = audit.unique_proof(folder, window=w, product=p, **spec.identity())
        check(len(proof['runs']) == len(spec.ARMS) * len(TICKS), 'GROUP_COUNT')
        for arm in arms:
            for tick in TICKS:
                item = proof['runs'][2 * spec.ARMS.index(arm) + tick - 1]
                record, stats = audit.read(folder, item)
                snap, body = record['snapshot'], record['result']['report']
                frozen = {k: v for k, v in snap.items() if k not in old.META - {'input_sha256'}}
                chosen = {AT(x['at']): {k: v for k, v in x.items() if k != 'status'} for x in body['applications']}
                check(len(chosen) == len(body['applications']) and snap['window'] == w and snap['product'] == p
                      and snap == spec.snapshot(frozen, body['filters'], chosen, arm, tick), 'SNAPSHOT')
                yield arm, tick, record, stats, frozen


def cohort(w, p, manifest, parent, registry, cases):
    root = lab.cross.transfer.DATA if w == 'transfer' else (
        old.direction.forward.OUTPUT if w == 'forward' else old.direction.market.directory(p))
    bars, crosses = audit.facts(p, root, manifest)
    results, checks, cards, signatures = {}, {}, [], {}
    for arm, t, record, stats, frozen in records(w, p):
        snap, body = record['snapshot'], record['result']['report']
        prior.report.consistent(registry, snap)
        events = body['filters']
        if arm == 'probe':
            control = parent['tables'][w][str(t)][arm]
            check(control['accounts'][p] == audit.account(stats) and
                  control['checks'][p]['input'] == snap['input_sha256'], 'PARENT_ACCOUNT')
            if t == 1:
                source, original, days = frozen, events, stats['days']
                proofs, pending = source_proofs(root, p, manifest, events)
        else:
            check(frozen == run.freeze(source, events, arm, snap['prefixes']), 'LINEAGE')
            if t == 1:
                verify_stream(arm, events, original, proofs, pending)
        signature = snap['input_sha256'], snap['selected'], snap['filters']
        check(signatures.setdefault(arm, signature) == signature and stats['days'] == days
              and stats['fills'] == len(body['native_fills']) and snap['rank'] == manifest['rank']
              and snap['factors'] == manifest['pins'] and stats['audit_pins'] == study.old.audit_pins()
              and all(snap[k] == source[k] for k in (*old.FIELDS, 'reference_input', 'interest')), 'MATCH')
        if w == 'transfer':
            lab.cross._minutes(snap, lab.cross.cohort()['verified'][p])
        audit.validate_cuts(snap['prefixes'], events, source['prefixes'])
        info = old.check_receipts(record, stats, bars, crosses)
        info.update(prior.holding.verify(body, bars, arm), residuals=audit.verify_residual(body, 'add'),
                    paths=prior.paths(body, stats), outcomes=outcomes.measure(bars, record, stats),
                    input=snap['input_sha256'])
        info['stages'] = dict(waiting=sum(e['reason'] == 'OBSERVE_THREE' for e in events),
                              third=sum('launch_origin' in e for e in events),
                              third_pass=sum('launch_origin' in e and e['action'] == 'OPEN' for e in events))
        if w == 'forward':
            cards.extend(joined(cases, arm, t, record, stats))
        results[arm, t], checks[arm, t] = stats, info
    return results, checks, cards


def cell(data, checks, expected, tick):
    table = {}
    for arm in ARMS:
        records, details = data[arm, tick], checks[arm, tick]
        check(records.keys() == data['probe', tick].keys() == details.keys(), 'SCOPE')
        total, accounts = prior.report.summarize(records, expected)
        net = [D(r['net']) for v in records.values() for r in v['rounds'] if r['closed']]
        summary = outcomes.combine([v['outcomes'] for v in details.values()])
        combined = summary['all']['total']
        check(D(combined['net']) == D(total['closed_net']) == sum(net) and combined['open'] == total['open_rounds']
              and all(combined[k] == total[k] for k in ('closed', 'wins')), 'CASH')
        row = table[arm] = dict(total=total, accounts=accounts, by=prior.report.distribution(records),
                               outcomes=summary, paths=prior.combine(list(details.values())),
                               without_trade=str(sum(net) - max(net)) if net else None,
                               positive=sorted(p for p in records if D(accounts[p]['closed_net']) > 0))
        for key in ('flow', 'stages'):
            row[key] = dict(sum((Counter(v[key]) for v in details.values()), Counter()))
        check(sum(D(g['net']) for g in row['paths'].values()) == D(total['closed_net'])
              and sum(g['wins'] for g in row['paths'].values()) == total['wins'], 'PATH_CASH')
        row['compare'] = {}
        for b in ('probe', 'swing'):
            if b in table and arm != b:
                metrics = prior.comparison(total, table[b]['total'])
                keys = ('complete', 'wins', 'net', 'closed_net', 'closed_breadth', 'drawdown', 'combined')
                row['compare'][b] = dict({k: metrics[k] for k in keys}, rounds=prior.report.paired(records, data[b, tick]))
        row['checks'] = {p: {k: v for k, v in c.items() if k != 'outcomes'} for p, c in details.items()}
    return table


def stability(tables):
    scores = {}
    for arm in ARMS:
        cells = [tables[w][str(t)][arm] for w in lab.first.WINDOWS for t in TICKS]
        stable = sorted(set.intersection(*(set(c['positive']) for c in cells)))
        scores[arm] = dict(positive=stable, combined={b: sum(c['compare'][b]['combined'] for c in cells)
                                                    for b in cells[0]['compare']},
                           without_best=sum(D(c['total']['closed_without_best']) > 0 for c in cells),
                           without_trade=sum(bool(c['without_trade']) and D(c['without_trade']) > 0 for c in cells))
    return scores


def collect(validation=None):
    parent = run.reference.parent()
    fields, lock = run.identity(), lab.cross.cohort()
    answers, groups = old.answers.collect(old.answers.ANSWERS.read_bytes())
    cases = groups['blind']
    check(answers == parent['original'] and len(cases) == 12, 'CALIBRATION')
    manifests = dict(universe=old.direction.market.evidence()[1], forward=old.direction.forward.manifests(study.PRODUCTS),
                     transfer=lock['manifests'])
    check(digest(manifests['forward']) == old.direction.forward.FACTORS_PIN, 'FORWARD')
    if validation:
        w, p = validation
        check(w in run.WINDOWS and p in manifests[w], 'VALIDATION')
        cohort(w, p, manifests[w][p], parent, {}, cases)
        print('RECEIPT_CHECK', w, p, flush=True)
        return
    tables, cards, registry, ids = {}, [], {}, set()
    for w in run.WINDOWS:
        data, checks = defaultdict(dict), defaultdict(dict)
        products = lab.cross.PRODUCTS if w == 'transfer' else study.PRODUCTS
        for p in products:
            if w == 'transfer' and p in lock['missing']:
                continue
            results, details, sheet = cohort(w, p, manifests[w][p], parent, registry, cases)
            for key, stats in results.items():
                check(stats['run_id'] not in ids, 'DUPLICATE')
                ids.add(stats['run_id'])
                data[key][p], checks[key][p] = stats, details[key]
            cards.extend(sheet)
            gc.collect()
            print('RECONCILED', w, p, flush=True)
        tables[w] = {str(t): cell(data, checks, products, t) for t in TICKS}
        for t in TICKS:
            check(tables[w][str(t)]['probe']['total'] == parent['tables'][w][str(t)]['probe']['total'],
                  'CONTROL_TOTAL')
    size = (len(lab.first.WINDOWS) * len(study.PRODUCTS) + len(lock['manifests'])) * len(TICKS)
    check(len(ids) == size * len(ARMS) and run.identity() == fields, 'MATRIX')
    for arm in ARMS:
        for t in TICKS:
            sheet = [r['case'] for r in cards if (r['arm'], r['tick']) == (arm, t)]
            check(sorted(sheet) == [f'D{i:02}' for i in range(1, 13)], 'CARD_MATRIX')
    return dict(identity=fields, counts=dict(new=size * len(run.ARMS), all=len(ids)), common=registry,
                tables=tables, stability=stability(tables), missing=lock['missing'],
                review=sorted(cards, key=lambda x: (x['arm'], x['tick'], x['case'])),
                audit=run.engine.pins([__file__, outcomes.__file__, prior.__file__, prior.report.__file__,
                                       prior.cards.__file__, audit.__file__, old.__file__, old.direction.__file__]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', nargs=2, metavar=('WINDOW', 'PRODUCT'))
    with localcontext() as ctx:
        ctx.prec = 28
        validation = parser.parse_args().check
        result = collect(validation)
        if not validation:
            path = run.ROOT / ('report-' + digest(result) + '.json')
            study.old.original.seal(path, result)
            print('SEALED', result['counts'], path.name, flush=True)
