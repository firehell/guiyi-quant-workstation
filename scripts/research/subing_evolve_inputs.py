"""Freeze a historical time slice without reading any strategy returns or owner answers."""
import argparse
from decimal import localcontext
import gc
from hashlib import sha256
import json

from app.backtest_center.codec import digest, encode
from scripts.research import subing_course_forward as forward, subing_v5_universe as market
from scripts.research.subing_atr_breadth import PRODUCTS
from scripts.research.subing_course_market import check

START, END, DAYS = '2026-08-19', '2026-12-02', 70
SUBSET = 'ap c cf j lh m p pk pp sr'.split()
ROOT = market.ROOT / 'output/subing-evolve-20261222'
DATA = ROOT / 'history'
SCOPE = '5bee110d8379da455bf0ba5bf9535cea15169817658aa7a9f21a0482bf96d52a'
PLAN = market.ROOT / 'docs/research/subing-evolve.md'


def protocol():
    header, _ = PLAN.read_bytes().split('\n## 开发试验'.encode(), 1)
    return sha256(header).hexdigest()


def source(product):
    check(sha256(market.INDEX.read_bytes()).hexdigest() == SCOPE and product in PRODUCTS, 'SCOPE')
    item = market.scope()[product]
    _, proof, snap, costs = market.source(product, item)
    days = proof['rank1_proof']
    rows = [r for r in days if START <= r['trading_day'] <= END]
    dates = [r['trading_day'] for r in rows]
    check(len(days) == 948 and len(dates) == DAYS and dates == sorted(set(dates))
          and (dates[0], dates[-1]) == (START, END) and days[-1]['trading_day'] == END, 'HISTORY_CALENDAR')
    return rows, proof, snap, costs


def plan(proof):
    pairs = []
    for segment, leg in zip(proof['segments'], proof['rollover']['legs'], strict=True):
        if segment['end'] < START or segment['start'] > END:
            continue
        raw = leg['config']
        check(raw['contract'] == segment['contract'] and raw['start'] == segment['start']
              and raw['end'] >= segment['end'] and raw['warmup_start'] < raw['start'], 'HISTORY_CONFIG')
        first = max(START, segment['start'])
        pairs.append((dict(segment, start=first, end=min(END, segment['end'])),
                      dict(raw, start=first, end=min(END, raw['end']))))
    check(pairs and pairs[0][0]['start'] == START and pairs[-1][0]['end'] == pairs[-1][1]['end'] == END
          and all(seg['end'] < following['start'] == cfg['end']
                  for (seg, cfg), (following, _) in zip(pairs, pairs[1:])), 'HISTORY_OVERLAP')
    return pairs


def identity(product, inputs):
    rank, proof, snap, costs = inputs
    legs = plan(proof)
    contracts = [row['contract'] for row, _ in legs]
    check(contracts == list(dict.fromkeys(r['contract'] for r in rank)) and all(
        'limit_one_lot' not in costs[c].get('order_policy', '') for c in contracts), 'HISTORY_LEGS')
    return dict(symbol=product, days=digest([r['trading_day'] for r in rank]),
                source=forward.identity(*inputs), legs=digest(legs), contracts=contracts)


def inventory():
    check(ROOT.resolve() == ROOT and DATA.resolve() == DATA, 'HISTORY_PATH')
    scope = {p: identity(p, source(p)) for p in PRODUCTS}
    check(len({item['days'] for item in scope.values()}) == 1 and len(scope) == 20, 'HISTORY_DATES')
    locked = dict(protocol=protocol(), source=scope, subset=SUBSET, scope=SCOPE)
    market.seal(DATA / 'inventory.json', encode(locked).encode())
    print('INVENTORY', digest(locked), len(scope), DAYS, flush=True)


def verified(product):
    inv = json.loads((DATA / 'inventory.json').read_bytes())
    inputs = source(product)
    check(inv['protocol'] == protocol() and inv['scope'] == SCOPE and inv['subset'] == SUBSET
          and inv['source'][product] == identity(product, inputs), 'HISTORY_SOURCE')
    return inputs


def factors(products):
    from scripts.research import subing_adaptive_universe47 as provider
    failed = []
    for p in products:
        rank = verified(p)[0]
        target = DATA / 'inputs' / (p + '.json')
        try:
            if not target.exists():
                market.factors_for_rank(p, dict(rank=digest(rank), start=START, end=END), rank,
                                        market_context=provider.local_market, destination=DATA)
            meta = json.loads(target.read_bytes())
            check(meta['rank'] == digest(rank) and set(meta['pins']) == {r['contract'] for r in rank},
                  'HISTORY_RANK')
            print('PREPARED', p, len(meta['pins']), flush=True)
        except Exception as exc:
            forward.blocked(p, exc)
            if isinstance(exc, ValueError) and str(exc).startswith(('FACTOR_', 'WARMUP_', 'RANK1_')):
                print(str(exc)[:90], flush=True)
            failed.append(p)
        gc.collect()
    check(not failed, 'HISTORY_BLOCKED_' + '_'.join(failed))


def daily_gaps(p):
    from scripts.research import subing_adaptive_universe47 as u
    rank = verified(p)[0]
    result = []
    with u.local_market() as market_data:
        for key in sorted({r['contract'] for r in rank}):
            days = [market.DAY(r['trading_day']) for r in rank if r['contract'] == key]
            first, last = days[0], days[-1]
            listed = market_data.catalog.contract_fact(p, key).listed_date
            span = market_data.catalog.trading_days(p, first, last)
            obs = u._frequency(market_data, p, key, '1d', listed, first, last, u.payload_hash(span), None)
            bad = [(i, b['trading_day'], b['quality']) for i, b in enumerate(obs['bars'])
                   if b['quality'] != 'VERIFIED']
            tail = obs['prefix_expected'] - (bad[-1][0] + 1 if bad else 0)
            print(key, listed, first, last, obs['prefix_expected'], obs['quality_counts'], tail, bad[-4:])
            result.append(dict(contract=key, listed=listed.isoformat(), first=first.isoformat(), last=last.isoformat(),
                               expected=obs['prefix_expected'], continuous=tail, data_hash=obs['raw_sha256'],
                               issues=[[day.isoformat(), problem] for _, day, problem in bad]))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('task', choices=('inventory', 'factors', 'daily'))
    parser.add_argument('products', nargs='*')
    args = parser.parse_args()
    with localcontext() as ctx:
        ctx.prec = 28
        if args.task == 'inventory':
            inventory()
        elif args.task == 'daily':
            for item in args.products:
                daily_gaps(item)
        else:
            factors(args.products or PRODUCTS)
