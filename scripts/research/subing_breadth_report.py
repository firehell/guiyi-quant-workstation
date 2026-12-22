"""Read the exact evidence sets and write a local, interactive comparison."""
from collections import Counter, defaultdict
from decimal import Context, Decimal as D, localcontext
from pathlib import Path
from statistics import median
import json
import os
import tempfile

from app.backtest_center.codec import digest, encode
from scripts.research import subing_breadth_evidence as evidence
from scripts.research import subing_breadth_portfolio as portfolio
from scripts.research import subing_breadth_review as review
from scripts.research.subing_course_market import check

study = evidence.study
ROOT = study.ROOT
NAMES = evidence.NAMES
PERIODS = ('15m', '30m', '60m')


def rate(wins, closed):
    return str(D(100) * wins / closed) if closed else None


def summarize(rows, base):
    products = {r['product']: r for r in base}
    check(len(rows) == len(products) == len({r['product'] for r in rows}), 'PEERS')
    values = [D(a['net']) for a in rows]
    wins = sum(r['wins'] for r in rows)
    closed = sum(r['closed'] for r in rows)
    profits = [D(v) for r in rows for v in r['profits']]
    check(wins == sum(v > 0 for v in profits) and len(profits) == closed, 'COUNT')
    decisions = Counter()
    improved = compared = 0
    for item in rows:
        anchor = products[item['product']]
        if item['closed'] and anchor['closed']:
            compared += 1
            improved += int(item['wins'] * anchor['closed'] > anchor['wins'] * item['closed'])
        decisions.update(item['vetoes'])
    total = sum(profits, D(0))
    return dict(wins=wins, closed=closed, rate=rate(wins, closed), mean=str(total / closed) if closed else None,
                avg_win=str(sum(x for x in profits if x > 0) / wins) if wins else None,
                avg_loss=str(sum(x for x in profits if x < 0) / sum(x < 0 for x in profits))
                if any(x < 0 for x in profits) else None,
                median=str(median(values)), positive=sum(n > 0 for n in values),
                positive_closed=sum(sum(map(D, r['profits'])) > 0 for r in rows),
                mark_only=sorted(r['product'] for r in rows if D(r['net']) > 0 and sum(map(D, r['profits'])) <= 0),
                avoided=sum(not r['closed'] and not r['open_qty'] and D(products[r['product']]['net']) < 0
                            for r in rows),
                no_entry=sum(not r['closed'] and not r['open_qty'] for r in rows),
                no_closed=sum(not r['closed'] for r in rows), improved=improved, compared=compared,
                open_qty=sum(r['open_qty'] for r in rows),
                better_net=sum(D(r['net']) > D(products[r['product']]['net']) for r in rows),
                median_dd=str(median(D(r['drawdown_pct']) for r in rows)),
                fees=str(sum(D(a['fees']) for a in rows)), vetoes=dict(decisions),
                take=sum(r['targets'].get('take', 0) for r in rows))


def transfer(rows, products, arm):
    index = {(r['window'], r['ticks'], r['product']): r for r in rows if r['arm'] == arm}
    check(len(index) == len(products) * 4, 'TRANSFER_SCOPE')

    def positive(w, p):
        return all(D(index[w, t, p]['net']) > 0 for t in (1, 2))

    def enough(w, p):
        return all(index[w, t, p]['closed'] >= 5 for t in (1, 2))

    before = [p for p in products if positive('universe', p) and enough('universe', p)]
    survived = [p for p in before if positive('forward', p)]
    stable = [p for p in products if all(positive(w, p) for w in study.WINDOWS)]
    closed_positive = [p for p in stable if all(
        D(index[w, t, p]['closed_net']) > 0 for w in study.WINDOWS for t in (1, 2))]
    periods = {f: [p for p in products if all(
        D(index[w, t, p]['by_frequency'].get(f, {}).get('net', 0)) > 0 for w in study.WINDOWS for t in (1, 2))]
        for f in PERIODS}
    return dict(arm=arm, front=before, survived=survived, stable=stable, closed_positive=closed_positive,
                sampled=[p for p in survived if enough('forward', p)], periods=periods)


def curves(records):
    """Read recorded settlements only. There is no reallocation or synthetic trade."""
    lines = {}
    for key, record in records.items():
        rows = record['result']['daily']
        values = [D(d['after']['equity']) for d in rows]
        check(len(values) == 484 and all(x > 0 for x in values), 'CURVE')
        lines[key] = [str(x) for x in values]
    return lines


def shared_inputs(shared):
    sources = {}
    for row in shared:
        arm = row['arm']
        directory = (study.old.ROOT / row['path']).parent
        tag = portfolio.identity(arm)
        _, proof = evidence.old.unique_proof(directory, **tag)
        item, = [r for r in proof['runs'] if r['run_id'] == row['run_id']]
        record, stats = evidence.old.read(directory, item, shared=True)
        check(stats['net'] == row['net'] and stats['closed'] == row['closed'], 'SHARED_RECORD')
        top = sorted((D(r['net']) for r in stats['rounds'] if r['closed'] and D(r['net']) > 0), reverse=True)
        closed = {p: str(sum((D(r['net']) for r in stats['rounds'] if r['closed'] and r['product'] == p), D(0)))
                  for p in stats['by_product']}
        row.update(closed_net=str(sum(map(D, closed.values()))), by_product_closed=closed,
                   top3=str(sum(top[:3])), positive=sum(D(a['net']) > 0 for a in stats['by_product'].values()),
                   top=str(top[0]) if top else None, targets=Counter())
        key = (arm, row['ticks'])
        check(key not in sources, 'SHARED_KEY')
        sources[key] = record
    lines = curves(sources)
    for row in shared:
        key = (row['arm'], row['ticks'])
        row['equity'] = lines[key]
        check(D(lines[key][-1]) - 1000000 == D(row['net']), 'EQUITY_NET')
    return sources


def verify_shared_targets(product, rows, shared, sources):
    series = evidence.bars(rows['baseline', 1]['snapshot'])
    for row in shared:
        arm, tick = row['arm'], row['ticks']
        single = rows[arm, tick]
        check(all(v == single['snapshot'][k] for k, v in row['sleeves'][product].items()), 'ARM_TAPE')
        if arm == 'baseline':
            continue
        result = sources[arm, tick]['result']
        body = single['result']['report']
        fills = [f for f in result['fills'] if f['contract'] in single['snapshot']['factors']]
        stats = evidence.target_checks(product, body['filters'], result['applications'][product], fills,
                                       result['management'][product], series)
        row['targets'].update(stats)


def explain(rows):
    table = defaultdict(lambda: [0, 0, D(0)])
    for r in rows:
        for name, (won, seen, net) in r['distribution'].items():
            item = table[name]
            item[0] += won
            item[1] += seen
            item[2] += D(net)
    return {k: [w, n, str(net)] for k, (w, n, net) in sorted(table.items())}


def window_summary(rows, w):
    results = []
    for t in (1, 2):
        cells = {a: [r for r in rows if (r['arm'], r['window'], r['ticks']) == (a, w, t)] for a in NAMES}
        check(all(len(cell) == 20 and {r['product'] for r in cell} == set(study.PRODUCTS)
                  for cell in cells.values()), 'PAIR_COUNT')
        for arm in NAMES:
            results.append(dict(arm=arm, window=w, ticks=t, causes=explain(cells[arm]),
                                **summarize(cells[arm], cells['baseline'])))
    return results


def collect():
    shared = portfolio.read()
    sources = shared_inputs(shared)
    singles, proofs = [], []
    for window in study.WINDOWS:
        for p in study.PRODUCTS:
            rows = {}
            for summary, record, proof in evidence.group(window, p):
                rows[summary['arm'], summary['ticks']] = record
                singles.append(summary)
            check(len(rows) == 10, 'EVIDENCE_GROUP')
            proofs.append(proof)
            if window == 'forward':
                verify_shared_targets(p, rows, shared, sources)
            print('READ', window, p, len(singles), flush=True)
    check(len(shared) == 8 and len({x['run_id'] for x in singles + shared}) == 408
          and len(set(proofs)) == 40, 'RUN_COVERAGE')
    for row in shared:
        del row['sleeves']
        row['targets'] = dict(row['targets'])
    summary = [item for w in study.WINDOWS for item in window_summary(singles, w)]
    for r in singles:
        del r['profits'], r['distribution']
    dates = [r['day'] for r in sources['baseline', 1]['result']['daily']]
    check(all([d['day'] for d in rec['result']['daily']] == dates for rec in sources.values()), 'COMMON_CALENDAR')
    sheet = review.publish(review.OUTPUT, review.render(review.ROOT, review.INDEX_SHA), verify=True)
    return dict(protocol=study.protocol(), modules=study.pins(), proofs=proofs, accounts=singles, portfolio=shared,
                dates=dates, review=sheet['page_sha256'], matrix=summary,
                migration=[transfer(singles, study.PRODUCTS, a) for a in NAMES])


def render(payload):
    template = Path(__file__).with_suffix('.html').read_text(encoding='utf-8')
    check(template.count('@@PAYLOAD@@') == 1, 'TEMPLATE')
    return template.replace('@@PAYLOAD@@', encode(payload).replace('<', r'\u003c'))


def main():
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify-window', choices=study.WINDOWS)
    parser.add_argument('--verify-primary', action='store_true')
    args = parser.parse_args()
    with localcontext(Context(prec=28)):
        if args.verify_window:
            rows = []
            for p in study.PRODUCTS:
                rows.extend(s for s, _, _ in evidence.group(args.verify_window, p))
                print('CHECKED', args.verify_window, p, len(rows), flush=True)
            for item in window_summary(rows, args.verify_window):
                print(encode({k: v for k, v in item.items() if k not in ('causes', 'vetoes')}))
            return
        payload = collect()
        if args.verify_primary:
            print(encode(dict(summary=digest(payload), migration=payload['migration'],
                              cases=[{k: row[k] for k in ('window', 'ticks', 'arm', 'wins', 'closed',
                                                         'positive', 'positive_closed', 'median', 'no_entry')}
                                     for row in payload['matrix']])))
            return
        from scripts.research import subing_breadth_stress_check
        payload['stress'] = subing_breadth_stress_check.read()
        check(len(payload['stress']) == 6 and len({r['run_id'] for key in ('stress', 'accounts', 'portfolio')
                                                   for r in payload[key]}) == 414, 'STRESS_COVERAGE')
    raw = render(payload)
    path = ROOT / 'index.html'
    check(path.resolve() == path and json.loads(raw.split('id="data" type="application/json">')[1].split('</script>')[0])
          == json.loads(encode(payload)), 'PAGE_PAYLOAD')
    with tempfile.TemporaryDirectory(dir=ROOT) as temp:
        staged = Path(temp) / 'report.html'
        staged.write_text(raw, encoding='utf-8')
        os.replace(staged, path)
    check(path.read_text(encoding='utf-8') == raw, 'READBACK')
    print(encode(dict(sha256=digest(payload), total=414, new=332, migration=payload['migration'])))


if __name__ == '__main__':
    main()
