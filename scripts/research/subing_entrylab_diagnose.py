"""Opening diagnostics from the first development window's completed native rounds only."""
from collections import defaultdict
from decimal import Decimal as D

from scripts.research import subing_evolve_report as audit
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import study


def groups(e):
    point, detail = e['structure'], e['facts']
    up = list(detail['upper'].values())
    band = e['band']['mean_tr']
    gap = D(detail['gap'])
    side = e['side']
    space = point['space_' + side.lower()]
    level = 'recent_high' if side == 'LONG' else 'recent_low'
    yield 'period', e['frequency']
    yield 'kind', e['kind']
    yield 'trend', point['trend'] == side
    yield 'break', detail['supports']['breakout']
    yield 'impulse', e['impulse']
    yield 'turns', e['turns']
    yield 'mid', detail['supports']['midpoint']
    yield 'day', bool(up[-1] and up[-1]['same_side'])
    yield 'agreement', all(u and u['trend'] for u in up)
    yield 'volume', detail['supports']['volume']
    yield 'space', 'ahead' if space else 'past' if point.get(level) else 'unknown'
    yield 'gap/TR', ('unknown' if not band else '<=1' if gap <= D(band) else '<=2' if gap <= 2 * D(band) else '>2')
    yield 'tick/TR', ('unknown' if not band else 'wide' if 10 * D(e['band']['tick']) <= D(band) else 'narrow')
    yield 'combination', (detail['supports']['volume'], detail['supports']['breakout'], up[-1]['same_side'])


def read_rules(prior, window, p, tick):
    folder = study.ROOT / window / p
    _, proof = audit.unique_proof(folder, window=window, product=p, pins=study.pins(),
                                  study_protocol=study.protocol(), audit=study.old.audit_pins())
    item = proof['runs'][2 * study.ARMS.index('rules') + tick - 1]
    record, stats = audit.read(folder, item)
    table = prior['tables'][window][str(tick)]['rules']
    snap = record['snapshot']
    check(snap['arm'] == 'rules' and snap['ticks'] == tick and snap['window'] == window and snap['product'] == p
          and snap['input_sha256'] == table['checks'][p]['inputs'] and
          audit.old.summarize(stats) == table['accounts'][p], 'CONTROL')
    return record, stats


def diagnose():
    prior = audit.prior_study()
    result = defaultdict(list)
    for p in study.PRODUCTS:
        for tick in (1, 2):
            record, stats = read_rules(prior, 'universe', p, tick)
            filters = record['result']['report']['filters']
            entries = {(e['contract'], e['at'], e['frequency'], e['side']): e for e in filters
                       if e['action'] == 'OPEN'}
            for r in stats['rounds']:
                if not r['closed']:
                    continue
                event = entries[r['contract'], r['signal_at'], r['frequency'], r['side']]
                for name, value in groups(event):
                    result[name, str(value), tick].append(D(r['net']))
    for key, amounts in sorted(result.items()):
        print(*key, sum(x > 0 for x in amounts), len(amounts), round(sum(amounts)))


if __name__ == '__main__':
    diagnose()
