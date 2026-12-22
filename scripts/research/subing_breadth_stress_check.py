"""Read-only check of the forward top-three exclusion experiment."""
from decimal import Decimal as D, localcontext

from app.backtest_center.codec import digest
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research import subing_breadth_portfolio as portfolio
from scripts.research import subing_dynamic_portfolio_checks as checks, subing_dynamic_report as report
from scripts.research.subing_atr_breadth import PRODUCTS
from scripts.research.subing_course_market import check
from scripts.research.subing_dynamic_replay import ROOT

EXCLUDED = ('jm', 'pp', 'ta')


def _selected(rows):
    return digest([{k: v for k, v in a.items() if k != 'status'} for a in rows])


def _signals(parent, run):
    """Independently bind the pre-exclusion tape to the actual control applications."""
    base, snap = parent['snapshot'], run['snapshot']
    actual = run['result']['applications']
    check(set(base['sleeves']) == set(snap['sleeves']) == set(actual) == set(PRODUCTS)
          and all(snap[k] == base[k] for k in ('window', 'study', 'variant', 'rank', 'preopen', 'products',
              'start', 'end', 'slip', 'capital', 'max_positions', 'max_margin', 'entry_budget', 'day_loss', 'delay'))
          and snap['excluded'] == list(EXCLUDED), 'STRESS_SCOPE')
    for p, old in base['sleeves'].items():
        before = _selected(parent['result']['applications'][p])
        check(before == old['selected'], 'STRESS_PARENT_SELECTION')
        expected = old
        if p in EXCLUDED:
            expected = dict(old, parent_selected=before, selected=digest([]),
                            decision_policy=old['decision_policy'] + '_no_entry')
            check(actual[p] == [], 'STRESS_APPLICATION')
        check(digest(snap['sleeves'][p]) == digest(expected)
              and _selected(actual[p]) == expected['selected'], 'STRESS_SLEEVE')


def _account(run, stats):
    snap, result = run['snapshot'], run['result']
    owners = {contract: p for p, s in snap['sleeves'].items() for contract in s['physical_contracts']}
    allowed = {k for k, p in owners.items() if p not in EXCLUDED}
    for p in EXCLUDED:
        check(result['management'][p] == [] and all(
            r['old_close'] is None and r['new_entry'] is None and r['outcome'] == 'FLAT'
            for r in result['rolls'][p]), 'STRESS_MANAGEMENT')
    for section in ('attempts', 'fills', 'trades'):
        for row in result[section]:
            check(row['contract'] in allowed and set(row.get('positions_before', {})) <= allowed
                  and set(row.get('positions_after', {})) <= allowed
                  and not set(row.get('occupied', [])).intersection(EXCLUDED), 'STRESS_ORDER')
    check(all(set(s['positions']) <= allowed for s in result['stops']), 'STRESS_STOP')
    changes = dict.fromkeys(PRODUCTS, D(0))
    peak = D(snap['capital'])
    dd = D(0)
    for day in result['daily']:
        check(set(day['pre']['positions']) <= allowed and set(day['after']['positions']) <= allowed
              and set(day['marks']) == set(day['changes']) == set(PRODUCTS), 'STRESS_POSITIONS')
        for p, delta in day['changes'].items():
            changes[p] += D(delta)
            marks = day['marks'][p]
            check(marks and all(owners.get(m['contract']) == p for m in marks), 'STRESS_MARK')
            if p in EXCLUDED:
                check(D(delta) == 0 and all(D(m[k]) == 0 for m in marks for k in
                      ('quantity', 'previous_quantity', 'net', 'gross', 'fees')), 'STRESS_EXCLUDED_BALANCE')
        equity = D(day['after']['equity'])
        peak = max(peak, equity)
        dd = max(dd, 1 - equity / peak)
    check(set(stats['by_product']) == set(PRODUCTS) and stats['additions'] == 0
          and all(r['contract'] in allowed and owners[r['contract']] == r['product']
                  for r in stats['rounds']), 'STRESS_ROUNDS')
    closed_net = D(0)
    for p, total in stats['by_product'].items():
        rows = [r for r in stats['rounds'] if r['product'] == p]
        closed = [D(r['net']) for r in rows if r['closed']]
        closed_net += sum(closed)
        check(changes[p] == D(total['net']) == sum(D(r['net']) for r in rows)
              and total['closed'] == len(closed) and total['wins'] == sum(n > 0 for n in closed)
              and total['open_qty'] == sum(r['open_qty'] for r in rows), 'STRESS_ATTRIBUTION')
    check(D(stats['net']) == sum(changes.values()) == D(result['daily'][-1]['after']['equity']) - D(snap['capital'])
          and D(stats['drawdown_pct']) == dd * 100 and all(
              stats[k] == sum(x[k] for x in stats['by_product'].values()) for k in ('closed', 'wins', 'open_qty')),
          'STRESS_TOTAL')
    return str(closed_net), sum(n > 0 for n in changes.values())


def read():
    from scripts.research import subing_breadth_stress as stress

    check(stress.ARMS == ('baseline', 'width', 'adaptive') and stress.EXCLUDED == EXCLUDED, 'STRESS_PLAN')
    rows = []
    with localcontext(MONEY_CONTEXT):
        for arm in stress.ARMS:
            controls = portfolio._pair(arm)
            if arm == 'baseline':
                totals = controls[0]['by_product']
                leaders = sorted(totals, key=lambda p: (-D(totals[p]['net']), p))[:3]
                check(controls[0]['ticks'] == 1 and sorted(leaders) == list(EXCLUDED), 'STRESS_TOP_THREE')
            folder, tag = stress.ROOT / arm, stress.identity(arm)
            proof, group = report.unique_proof(folder, **tag)
            check([r['ticks'] for r in group['runs']] == [1, 2], 'STRESS_PAIR')
            for control, item in zip(controls, group['runs'], strict=True):
                parent = report.previous.read(ROOT / control['path'])
                check(digest(parent['snapshot']) == parent['run_id'] == control['run_id']
                      and digest(parent['result']) == parent['result_sha256'] == control['result_sha256'],
                      'STRESS_CONTROL')
                run, stats = report.read(folder, item, shared=True)
                snap = run['snapshot']
                check(run['run_id'] != parent['run_id'] and all(snap[k] == v for k, v in tag.items())
                      and control['ticks'] == item['ticks'] == snap['slip'] == stats['ticks'], 'STRESS_ACCOUNT')
                _signals(parent, run)
                closed, positive = _account(run, stats)
                path = folder / (run['run_id'] + '.json')
                rows.append(dict({k: v for k, v in stats.items() if k != 'rounds'}, arm=arm,
                                 parent_run_id=parent['run_id'], closed_net=closed, positive=positive,
                                 checks=checks.verify(run), path=str(path.relative_to(ROOT)),
                                 proof=str(proof.relative_to(ROOT))))
    return rows
