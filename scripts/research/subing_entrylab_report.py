"""Reconcile the complete native matrix and attribute changes only to filled rounds."""
import argparse
from collections import Counter, defaultdict
from datetime import timezone
from decimal import Decimal as D, localcontext
import gc

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_diagnose as diagnosis, subing_entrylab_external as external
from scripts.research import subing_entrylab_replay as replay, subing_evolve_report as audit
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study

old, entries = audit.old, replay.entries
WINDOWS = (*replay.WINDOWS, *external.WINDOWS)


def group(w, p):
    if w == 'transfer':
        return external.group(p)
    folder = replay.ROOT / w / p
    _, proof = audit.unique_proof(folder, window=w, product=p, **replay.identity())
    check(len(proof['runs']) == len(TICKS) * len(replay.ARMS), 'GROUP_SIZE')
    return proof['runs']


def pairs(w, p, prior, runs):
    if w == 'transfer':
        yield from external.verify(p)
        return
    for tick in TICKS:
        yield 'rules', tick, *diagnosis.read_rules(prior, w, p, tick)
    items = iter(runs)
    for arm in replay.ARMS:
        for tick in TICKS:
            record, stats = audit.read(replay.ROOT / w / p, next(items))
            snap, body = record['snapshot'], record['result']['report']
            frozen = {k: v for k, v in snap.items() if k not in old.META - {'input_sha256'}}
            chosen = {AT(x['at']): {k: v for k, v in x.items() if k != 'status'} for x in body['applications']}
            check(len(chosen) == len(body['applications']) and
                  snap == replay.snapshot(frozen, body['filters'], chosen, arm, tick), 'RECEIPT_ID')
            yield arm, tick, record, stats


def validate_signals(snap, events, bars):
    sources = {key: pin for key, pin, *_ in snap['files']}
    counts = Counter()
    for e in events:
        proof = e.get('entry_check')
        if proof is None:
            check(e['action'] != 'OPEN', 'NO_PROOF')
            continue
        parent = replay.original(e)
        why = entries.reason(parent, proof, snap['arm'])
        check(e['reason'] == why and e['action'] == ('OPEN' if why == 'PASS' else 'SKIP'), 'WRONG_BRANCH')
        key, freq, at = e['contract'], e['frequency'], AT(e['at'])
        a, b = old.direction._bar(bars, key, freq, at)
        check(b['source'] == e['source'] and D(b['volume']) == D(e['volume'])
              and D(a['volume']) == D(e['previous']) and proof['space'] == entries.ahead(e)
              and e['impulse'] == (proof['breakout'] and D(b['volume']) >= 3 * D(a['volume']) > 0),
              'SIGNAL_PROOF')
        if proof['interest']:
            for item, row in zip(proof['interest'], (a, b), strict=True):
                time = AT(item['through'])
                check(time == AT(row['bar_end']) and D(item['value']) >= 0 and
                      item['source'] == sources[key] + ':' + time.astimezone(timezone.utc).isoformat(), 'OI_SOURCE')
        if proof['clock']:
            times = [AT(r['through']) for r in proof['clock']]
            days = [r['day'] for r in proof['clock']]
            check(len(times) == len(set(days)) == 5 and times == sorted(set(times), reverse=True)
                  and max(days) < e['trading_day'], 'SESSION_SAMPLE')
            for sample, t in zip(proof['clock'], times, strict=True):
                _, bar = bars[key, freq, t]
                check(t <= AT(sample['known']) == AT(bar['confirmed_at']) < at and
                      t.astimezone(entries.timing.LOCAL).time() == at.astimezone(entries.timing.LOCAL).time()
                      and bar['source'] == sample['source'] and bar['trading_day'] == sample['day']
                      and D(bar['volume']) == D(sample['volume']) and bar['epoch'] == b['epoch'], 'SESSION_SOURCE')
        counts[why] += 1
    return dict(counts)


def consistent(registry, snap):
    """A cost pair or individual product check cannot detect drift between products."""
    check(snap['ticks'] in TICKS and snap['money_policy'] == dict(initial='1000000', commission='dated',
          slippage_ticks=snap['ticks']) and snap['slippage_ticks'] == snap['ticks'], 'COST_POLICY')
    execution = digest({k: snap[k] for k in ('execution', 'engine', 'rollover', 'availability_policy', 'add')})
    check(registry.setdefault('execution', execution) == execution, 'ENGINE_DRIFT')
    group_key = snap['window'] + '/' + snap['study']
    complete = digest(snap['modules'])
    scopes = registry.setdefault('scopes', {})
    check(scopes.setdefault(group_key, complete) == complete, 'MODULE_SCOPE_DRIFT')
    modules = registry.setdefault('modules', {})
    for name, pin in snap['modules'].items():
        check(modules.setdefault(name, pin) == pin, 'SHARED_MODULE_DRIFT')


def cohort(w, p, manifest, prior, runs, cases, registry):
    root = external.transfer.DATA if w == 'transfer' else (
        old.direction.forward.OUTPUT if w == 'forward' else old.direction.market.directory(p))
    bars, crosses = audit.facts(p, root, manifest)
    data, checks, cards = {}, {}, []
    signatures = {}
    for arm, tick, record, stats in pairs(w, p, prior, runs):
        snap, body = record['snapshot'], record['result']['report']
        consistent(registry, snap)
        events = body['filters']
        if arm == 'rules' and tick == 1:
            anchor = snap
            expected_days = stats['days']
        check((arm, tick) not in data and snap['arm'] == arm and snap['ticks'] == tick
              and snap['window'] == w and snap['product'] == p and stats['days'] == expected_days
              and snap['factors'] == manifest['pins'] and snap['rank'] == manifest['rank']
              and all(snap[k] == anchor[k] for k in (*old.FIELDS, 'reference_input', 'interest'))
              and (arm == 'rules' or snap['entry'] == ['15m', '30m', '60m'])
              and stats['audit_pins'] == study.old.audit_pins() and stats['fills'] == len(body['native_fills']),
              'COHORT_INPUTS')
        signatures[arm, tick] = snap['filters'], snap['selected'], snap['input_sha256']
        if arm != 'rules':
            check(digest([replay.original(e) for e in events]) == anchor['filters']
                  and (w == 'transfer' or snap['parent_input'] == anchor['input_sha256']), 'BASE_EVENTS')
        if arm == 'trail':
            check(signatures[arm, tick][:2] == signatures['force', tick][:2], 'ENTRY_SCHEDULE')
        if tick == 2:
            check(signatures[arm, 1] == signatures[arm, 2], 'COST_PAIR')
        audit.validate_cuts(snap['prefixes'], events, anchor['prefixes'])
        info = old.check_receipts(record, stats, bars, crosses)
        info['locked'] = replay.holding.verify(body, bars, arm)
        info['filters'] = validate_signals(snap, events, bars) if arm != 'rules' else {}
        # The older verifier calls submitted-order settlement 'add' (its only user in that study).
        receipt_mode = 'add' if snap['receipt_policy'] == replay.settle.VERSION else 'rules'
        info['residuals'] = audit.verify_residual(body, receipt_mode)
        if tick == 1 and cases:
            cards.extend(old.match(cases, arm, body, stats))
        data[arm, tick] = stats
        checks[arm, tick] = dict(info, input=snap['input_sha256'])
    check(len(data) == len(TICKS) * len(external.ARMS), 'COHORT_SIZE')
    return data, checks, cards


def settled(stats):
    done = [r for r in stats['rounds'] if r['closed']]
    indexed = {(r['contract'], r['side'], r['frequency'], r['signal_at'], r['entry_at']): D(r['net']) for r in done}
    check(len(indexed) == len(done) == stats['closed'], 'TRADE_IDENTITY')
    return indexed


def pnl(values):
    rows = list(values)
    return dict(count=len(rows), wins=sum(n > 0 for n in rows), net=str(sum(rows, D(0))))


def paired(current, base):
    diff = audit.changes(current, base)
    old_only, new_only, common, top = [], [], [], []
    for p, stats in current.items():
        orig, now = settled(base[p]), settled(stats)
        old_only.extend(orig[k] for k in orig.keys() - now.keys())
        new_only.extend(now[k] for k in now.keys() - orig.keys())
        common.extend((orig[k], now[k]) for k in sorted(orig.keys() & now.keys()))
        winners = [v for v in orig.values() if v > 0]
        if winners:
            top.extend((orig[k], now.get(k)) for k in orig if orig[k] == max(winners))
    shared = [(a, b) for a, b in top if b is not None]
    delta = sum(new_only) - sum(old_only) + sum(b - a for a, b in common)
    check(delta == sum(sum(settled(current[p]).values()) - sum(settled(base[p]).values()) for p in base),
          'ROUND_DELTA')
    return dict(diff, removed=pnl(old_only), added=pnl(new_only), shared_base=pnl(a for a, _ in common),
                shared_current=pnl(b for _, b in common), largest_retained=pnl(b for _, b in shared),
                largest_base=pnl(a for a, _ in shared), largest_missing=len(top)-len(shared), delta=str(delta))


def distribution(records):
    result = {}
    rows = [r for stats in records.values() for r in stats['rounds'] if r['closed']]
    for key, groups in [('frequency', ['15m', '30m', '60m']), ('side', ['LONG', 'SHORT'])]:
        result[key] = {g: pnl(D(r['net']) for r in rows if r[key] == g) for g in groups}
        check(sum(a['count'] for a in result[key].values()) == len(rows), 'UNMAPPED_ROUND')
    return result


def summarize(records, expected):
    accounts = {p: audit.account(s) for p, s in records.items()}
    total = audit.summary(records, expected)
    amounts = [D(a['closed_net']) for a in accounts.values()]
    check(sum(amounts) == D(total['closed_net']), 'CLOSED_NET')
    total.update(closed_positive=sum(n > 0 for n in amounts), closed_without_best=str(sum(amounts) - max(amounts)))
    return total, accounts


def compare(total, base):
    tests = audit.compare(total, base)
    tests.pop('passed')
    closed = D(total['closed_net']) > D(base['closed_net'])
    return dict(tests, closed_net=closed, improved=closed and all(tests[key] for key in
                ('complete', 'enough', 'wins', 'net', 'breadth', 'drawdown')),
                broad=tests['complete'] and total['closed_positive'] * 2 > total['expected']
                and D(total['closed_without_best']) > 0)


def summarize_cell(data, checks, expected, tick):
    result = {}
    for arm in external.ARMS:
        rec, details = data[arm, tick], checks[arm, tick]
        total, accounts = summarize(rec, expected)
        item = dict(total=total, accounts=accounts, checks=details, by=distribution(rec),
                    flow=dict(sum((Counter(m['flow']) for m in details.values()), Counter())),
                    filters=dict(sum((Counter(m['filters']) for m in details.values()), Counter())),
                    locked=sum(m['locked'] for m in details.values()))
        if arm != 'rules':
            against = set(('rules', entries.PARENT[arm]))
            if arm == 'force':
                against.add('impulse')
            if arm == 'clock':
                against.add('force')
            item['compare'] = {other: dict(compare(total, result[other]['total']),
                                           rounds=paired(rec, data[other, tick])) for other in sorted(against)}
        result[arm] = item
    return result


def stability(tables):
    cells = [tables[w][str(t)] for w in replay.WINDOWS for t in TICKS]
    out = {}
    for arm in external.ARMS:
        def stable(metric):
            return sorted(p for p in study.PRODUCTS if all(D(c[arm]['accounts'][p][metric]) > 0 for c in cells))
        row = dict(closed_all=stable('closed_net'), marked_all=stable('net'))
        if arm != 'rules':
            row.update(improved=sum(c[arm]['compare']['rules']['improved'] for c in cells),
                       broad=sum(c[arm]['compare']['rules']['broad'] for c in cells),
                       better_all=sorted(p for p in study.PRODUCTS if all(
                           D(c[arm]['accounts'][p]['closed_net']) > D(c['rules']['accounts'][p]['closed_net'])
                           for c in cells)))
        out[arm] = row
    return out


def calibration(cards, cases):
    expected = {r['card']['case']: r['owner']['action'] for r in cases}
    check(sorted(expected) == [f'D{i:02}' for i in range(1, 13)] + ['H01', 'H02'], 'CARD_SET')
    for arm in external.ARMS:
        found = [c['case'] for c in cards if c['arm'] == arm]
        check(len(found) == len(set(found)) and set(found) <= expected.keys(), 'DUPLICATE_CARD')
        for key in sorted(expected.keys() - set(found)):
            check(key.startswith('H'), 'ENTRY_CARD_MISSING')
            cards.append(dict(arm=arm, case=key, target=expected[key], prediction=None,
                              reason='NO_COMPARABLE_POSITION'))
    return sorted(cards, key=lambda c: (c['arm'], c['case']))


def collect(check_only=False):
    lock = external.cohort()
    prior = audit.prior_study()
    original, groups = old.answers.collect(old.answers.ANSWERS.read_bytes())
    check(original == prior['original'], 'ANSWERS')
    cases = [r for items in groups.values() for r in items]
    manifests = dict(universe=old.direction.market.evidence()[1], forward=old.direction.forward.manifests(study.PRODUCTS),
                     transfer=lock['manifests'])
    check(digest(manifests['forward']) == old.direction.forward.FACTORS_PIN, 'FORWARD')
    expected = {w: external.PRODUCTS if w == 'transfer' else study.PRODUCTS for w in WINDOWS}
    active = {w: [p for p in expected[w] if w != 'transfer' or p not in lock['missing']] for w in WINDOWS}
    if check_only:
        registry = {}
        for w in WINDOWS:
            p = active[w][0]
            cohort(w, p, manifests[w][p], prior, group(w, p), [], registry)
            print('RECEIPT_CHECK', w, p, flush=True)
        return
    proofs = {(w, p): group(w, p) for w in WINDOWS for p in active[w]}
    ids = [r['run_id'] for items in proofs.values() for r in items]
    check(len(set(ids)) == len(ids), 'DUPLICATE_RUN')
    tables, cards, results = {}, [], set()
    registry = {}
    for w in WINDOWS:
        records, checks = defaultdict(dict), defaultdict(dict)
        for p in active[w]:
            data, meta, review = cohort(w, p, manifests[w][p], prior, proofs[w, p],
                                        cases if w == 'forward' else [], registry)
            cards.extend(review)
            for k, stats in data.items():
                check(stats['run_id'] not in results, 'REUSED_ACCOUNT')
                results.add(stats['run_id'])
                records[k][p], checks[k][p] = stats, meta[k]
            del data, meta
            gc.collect()
            print('RECONCILED', w, p, flush=True)
        tables[w] = {str(t): summarize_cell(records, checks, expected[w], t) for t in TICKS}
    check(set(ids) <= results and len(results) == sum(map(len, active.values())) * len(TICKS) * len(external.ARMS),
          'RUN_DENOMINATOR')
    return dict(development=replay.identity(), transfer=external.identity(), missing=lock['missing'],
                counts=dict(new=len(ids), all=len(results)), groups=digest([proofs[k] for k in sorted(proofs)]),
                review=calibration(cards, cases), original=original, tables=tables, stability=stability(tables),
                common=registry,
                audit=replay.engine.pins([__file__, diagnosis.__file__, audit.__file__, old.__file__,
                                          old.direction.__file__]))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--check', action='store_true', help='Only check first receipt group in each window')
    args = parser.parse_args()
    with localcontext() as ctx:
        ctx.prec = 28
        result = collect(args.check)
        if not args.check:
            path = replay.ROOT / ('report-' + digest(result) + '.json')
            study.old.original.seal(path, result)
            print('SEALED', result['counts'], path.name, flush=True)
