"""Summarize already audited rounds without reconstructing hypothetical orders."""
from collections import defaultdict
from decimal import Decimal as D

from app.backtest_center.codec import encode
from scripts.research import subing_dynamic_report as previous
from scripts.research.subing_course_market import check
from scripts.research.subing_dynamic_chain import chains


def baseline(window, product, model='focus'):
    folder = previous.OUT / window / product
    replay = previous.replay
    _, group = previous.unique_proof(folder, window=window, product=product, pins=replay.pins(),
                                     protocol=replay.protocol(), audit=replay.audit_pins())
    pairs = {}
    for item in group['runs']:
        record, stats = previous.read(folder, item)
        snap = record['snapshot']
        previous.validate_snapshot(snap, window, product, replay.pins())
        if snap['variant'] == model:
            check(snap['ticks'] not in pairs and stats['audit_pins'] == replay.audit_pins(), 'PRIOR_ARM')
            pairs[snap['ticks']] = (record, stats)
    check(set(pairs) == {1, 2}, 'PRIOR_PAIR')
    return pairs


def classify(record, stats):
    report = record['result']['report']
    events = {(r['contract'], r['at'], r['frequency']): r for r in report['filters'] if r['reason'] == 'PASS'}
    at = previous.AT
    gross = [(at(m['at']), D(m['gross'])) for m in report['management'] if 'gross' in m]
    for row in chains(report, stats['rounds']):
        if not row['closed']:
            continue
        event = events[row['contract'], row['signal_at'], row['frequency']]
        head, *_, tail = row['steps']
        check(head['action'] == 'OPEN' and tail['action'] == 'EXIT' and not tail['left']
              and row['side'] == event['side'], 'CHAIN')
        early = next((s for s in row['steps'] if s['action'] in ('ADD', 'EXIT')), None)
        # Before any add or exit, gross refers to the first fill only.
        seen = [v for t, v in gross if at(head['receipt']) <= t < at(early['receipt'])]
        yield dict(exit=tail['reason'] or 'ROLLOVER', period=row['frequency'], kind=event['kind'],
                   side=row['side'], aligned=event['attention']['side'] == row['side'],
                   volume=D(event['volume']) >= D(event['previous']) > 0,
                   gross_now=max(seen, default=D(0)) > 0, added=bool(row['additions']),
                   profitable=D(row['net']) > 0, pnl=D(row['net']))


def summarize(rows):
    groups = defaultdict(list)
    for row in rows:
        for name, value in row.items():
            if name not in ('pnl', 'profitable'):
                groups[f'{name}={value}'].append(row)
    return {key: [sum(r['profitable'] for r in group), len(group), str(sum(r['pnl'] for r in group))]
            for key, group in sorted(groups.items())}


if __name__ == '__main__':
    for window in ('universe', 'forward'):
        for name in ('focus', 'daily'):
            cases = [r for p in previous.previous.PRODUCTS for r in classify(*baseline(window, p, name)[1])]
            print(window, name, encode(summarize(cases)), flush=True)
