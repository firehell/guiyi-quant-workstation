"""Bind five transfer products to archived native snapshots and physical MDS inputs, no accounts."""
import argparse
from contextlib import contextmanager
from dataclasses import fields
from decimal import Decimal as D, localcontext
from hashlib import sha256
from itertools import groupby
import json
import os
from pathlib import Path
import sys
import sysconfig

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest, encode
from scripts.research import subing_evolve_inputs as old
from scripts.research.subing_course_market import check

PRODUCTS = ('ps', 'lc', 'sh', 'sm', 'si')
START, END, DAYS = '2025-01-08', '2026-04-08', 300
DATA = old.market.ROOT / 'output/subing-entrylab-20261223/transfer'
LOCK = DATA / 'cohort.json'


def source(p):
    market = old.market
    check(p in PRODUCTS and sha256(market.INDEX.read_bytes()).hexdigest() == old.SCOPE, 'SCOPE')
    item = market.scope()[p]
    _, proof, snap, costs = market.source(p, item)
    rank = [r for r in proof['rank1_proof'] if START <= r['trading_day'] <= END]
    days = [r['trading_day'] for r in rank]
    check(len(days) == DAYS and sorted(set(days)) == days and (days[0], days[-1]) == (START, END), 'CALENDAR')
    return rank, proof, snap, costs


def prepare():
    check(DATA == DATA.resolve(), 'PATH')
    for p in PRODUCTS:
        rank, *_ = source(p)
        contracts = list(dict.fromkeys(r['contract'] for r in rank))
        target = DATA / 'inputs' / (p + '.json')
        if not target.exists():
            try:
                old.market.factors_for_rank(p, dict(rank=digest(rank), start=START, end=END), rank,
                                            market_context=None, destination=DATA)
            except ValueError as exc:
                if not str(exc).startswith(('FACTOR_', 'WARMUP_', 'RANK1_')):
                    raise
                old.market.seal(DATA / 'missing' / (p + '.json'), encode(dict(
                    rank=digest(rank), status='DATA_INSUFFICIENT', reason=str(exc))).encode())
                print('MISSING', p, str(exc)[:90], flush=True)
                continue
        meta = json.loads(target.read_bytes())
        check(meta['rank'] == digest(rank) and set(meta['pins']) == set(contracts), 'RANK')
        print('PREPARED', p, len(meta['pins']), flush=True)


def plan(proof):
    rows = []
    for segment, leg in zip(proof['segments'], proof['rollover']['legs'], strict=True):
        if segment['end'] < START or segment['start'] > END:
            continue
        cfg = leg['config']
        check(segment['contract'] == cfg['contract'] and segment['start'] == cfg['start']
              and cfg['end'] >= segment['end'] and cfg['warmup_start'] < cfg['start'], 'LEG_DRIFT')
        start = max(START, segment['start'])
        rows.append((dict(segment, start=start, end=min(END, segment['end'])),
                     dict(cfg, start=start, end=min(END, cfg['end']))))
    check(rows and rows[0][0]['start'] == START and rows[-1][0]['end'] == rows[-1][1]['end'] == END
          and all(seg['end'] < following['start'] == cfg['end']
                  for (seg, cfg), (following, _) in zip(rows, rows[1:])), 'LEG_COVERAGE')
    return rows


def sessions():
    from app.backtest_center.selection import _dated_sessions
    from scripts.research import subing_adaptive_universe47 as u
    with u.local_market() as market:
        for p in PRODUCTS:
            rank, proof, *_ = source(p)
            legs = plan(proof)
            _, raw = legs[0]
            days = market.catalog.trading_days(p, old.market.DAY(raw['warmup_start']), old.market.DAY(END))
            windows = {str(d): _dated_sessions(market, p, d) for d in days}
            check([day for day in windows if START <= day] == [r['trading_day'] for r in rank], 'MDS_CALENDAR')
            old.market.seal(DATA / 'sessions' / (p + '.json'), encode(windows).encode())
            print('SESSIONS', p, len(days), digest(windows), flush=True)


def sm_gap():
    """Repeat the exact interrupted factor query and count uninterrupted, eligible daily bars."""
    from scripts.research import subing_adaptive_universe47 as u
    p, key = 'sm', 'SM2603'
    days = [old.market.DAY(r['trading_day']) for r in source(p)[0] if r['contract'] == key]
    first, last = days[0], days[-1]
    with u.local_market() as market:
        listed = market.catalog.contract_fact(p, key).listed_date
        span = market.catalog.trading_days(p, first, last)
        obs = u._frequency(market, p, key, '1d', listed, first, last, u.payload_hash(span), None)
    rows = obs['bars']
    n = obs['prefix_expected']
    check(obs['owned_status'] == 'VERIFIED' and all(
        r['phase'] == 'LISTING_PREFIX' for r in rows[:n]), 'GAP_SCOPE')
    bad = [(i, str(r['trading_day']), r['quality']) for i, r in enumerate(rows[:n])
           if not r['completed'] or r['quality'] != 'VERIFIED']
    continuous = n - bad[-1][0] - 1 if bad else n
    check(bad and 0 <= continuous < 120, 'SM_REVIEW')
    gap = dict(contract=key, first=str(first), last=str(last), listed=str(listed),
               expected=n, continuous=continuous, required=120, data_hash=obs['raw_sha256'],
               issues=[[day, why] for _, day, why in bad])
    old.market.seal(DATA / 'missing' / 'sm-daily.json', encode(gap).encode())
    print('WARMUP', key, first, n, continuous, obs['quality_counts'], bad[-3:], flush=True)


def read(path):
    check(path == path.resolve() and path.is_relative_to(DATA), 'PATH')
    return json.loads(path.read_bytes())


@contextmanager
def exact(product, current):
    from scripts.research import subing_evolve_coverage as coverage
    from app.backtest_center.plus_bundle_access import bundle_access
    rank, _, snap, _ = source(product)
    prior = current.parent / '.guiyi-plus-step2-20261203-9j9bq2bb' / 'bundle'
    root = DATA / 'native' / 'bundle'
    check(all(x == x.resolve() for x in (root, current, prior)), 'BUNDLE_ROOT')
    files = snap['data_files']
    with bundle_access(prior), bundle_access(current):
        for name, pin in coverage.STORES.items():
            coverage.restore(root, name, pin, [prior])
        for name in coverage.native.BASE_FILES:
            coverage.restore(root, name, files[name], [prior, current])
        for c in sorted({r['contract'] for r in rank}):
            name = c + '.h5'
            coverage.restore(root, 'h5/future/' + name, files[name], [current, prior])
    with bundle_access(root):
        yield root


def terms(cfg, packet, profile):
    """Preserve native money inputs (including SI's separate archive) and apply dated lot limits."""
    from app.backtest_center.plus_costs import DatedCosts
    from scripts.research.subing_original_settlement37 import default_index
    from scripts.research.subing_v5_transfer import TransferCosts
    c = cfg.contract
    index = default_index() if cfg.product == 'si' else None
    cost = DatedCosts.load(index, c, packet.days, signal_frequency=cfg.signal_frequency,
                           minimum_order_size=True, verified_sessions=packet.sessions)
    check(cost.profile_id == profile['cost_profile_id'] and cost.artifact_sha256 == profile['cost_artifact_sha256']
          and not cost.order_policy and cost.minimum_market_bounds.keys() == packet.days.keys(), 'COST_' + c)
    if index:
        check(cost.historical_costs.index_sha256 == profile['historical_cost_index_sha256']
              and cost.order_terms_sha256 == profile['historical_order_terms_sha256'], 'HISTORICAL_' + c)
    check(all(profile['margin_change_at_preceding_settlement'].get(str(k)) == str(v)
              for k, v in cost.effective_at_settlement.items() if k in packet.days), 'SETTLEMENT_' + c)
    data = cost.path.read_bytes()
    check(sha256(data).hexdigest() == (cost.order_terms_sha256 or cost.artifact_sha256), 'ORDER_TERMS')
    raw = json.loads(data)
    rows = {r['trading_date']: r for r in raw['rows'] if r['contract'] == c}
    limits = {}
    for day, (lower, _, upper) in cost.minimum_market_bounds.items():
        val = rows[str(day)]['max_order_quantity']
        cap = D(val) if val is not None else None
        check(cap is None or cap.is_finite() and cap >= lower and cap == int(cap), 'ORDER_CAP')
        if cost.opening_budget:
            check(cost.opening_budget.days[day][1] == cap, 'BUDGET')
        limits[day] = (lower, upper, int(cap) if cap is not None else None)
    args = {f.name: getattr(cost, f.name) for f in fields(cost)}
    args['quantity_limits'] = limits
    result = TransferCosts(**args)
    result.verify_unchanged()
    return result


def packets(product, bundle, inputs, windows):
    from app.backtest_center.plus_inputs import NativeConfig, preflight
    _, proof, snap, costs = inputs
    specs, segments = [], []
    for segment, raw in plan(proof):
        cfg = NativeConfig.from_effective(raw)
        check(cfg.product == product and cfg.signal_frequency == '15m' and cfg.commission_multiplier == 1
              and cfg.minimum_order_size and cfg.execution_delay_minutes == 0, 'CONFIG')
        sessions = {k: v for k, v in windows.items() if raw['warmup_start'] <= k <= raw['end']}
        packet = preflight(cfg, bundle, sessions=sessions)
        files, profile = snap['data_files'], costs[cfg.contract]
        check(all(files[k] == v for k, v in packet.snapshot()['data_files'].items()) and
              files[cfg.contract + '.dated_cost_profile.json'] == profile['cost_artifact_sha256'], 'FILES')
        specs.append((cfg, packet, terms(cfg, packet, profile)))
        segments.append(segment)
    return specs, segments


def load(product, bundle, lock):
    from scripts.research.subing_v5_batch import attach
    inputs = source(product)
    rank = inputs[0]
    windows = read(DATA / 'sessions' / (product + '.json'))
    check(product in lock['manifests'] and identity(inputs, windows) == lock['sources'][product], 'SOURCE')
    specs, segments = packets(product, bundle, inputs, windows)
    meta = lock['manifests'][product]
    check(meta['rank'] == digest(rank) and meta == read(DATA / 'inputs' / (product + '.json')), 'RANK')
    minutes, _, physical, _ = attach(product, meta, specs, rank, directory=DATA, expected_days=DAYS)
    check({k: part.identity for k, part in physical.items()} == meta['pins'], 'PHYSICAL')
    return specs, segments, rank, minutes, physical


def identity(inputs, windows):
    rank, proof, _, _ = inputs
    intervals = []
    for key, rows in groupby(rank, key=lambda x: x['contract']):
        days = [r['trading_day'] for r in rows]
        intervals.append((key, days[0], days[-1]))
    check([(s['contract'], s['start'], s['end']) for s, _ in plan(proof)] == intervals, 'CONTRACT_LIST')
    return dict(prior=old.forward.identity(*inputs), sessions=digest(windows), plan=digest(plan(proof)),
                days=digest([r['trading_day'] for r in rank]))


def freeze(current):
    from scripts.research import subing_course_verify as verify, subing_relearn_add as add
    result = dict(sources={}, manifests={}, missing={}, verified={})
    for p in PRODUCTS:
        inputs = source(p)
        windows = read(DATA / 'sessions' / (p + '.json'))
        result['sources'][p] = identity(inputs, windows)
        if p == 'sm':
            block = read(DATA / 'missing' / 'sm.json')
            gap = read(DATA / 'missing' / 'sm-daily.json')
            check(block == dict(rank=digest(inputs[0]), status='DATA_INSUFFICIENT', reason='WARMUP_SM2603_1d')
                  and gap['contract'] == 'SM2603' and gap['continuous'] < gap['required'] == 120
                  and not (DATA / 'inputs' / 'sm.json').exists(), 'RECHECK_SM')
            result['missing'][p] = dict(block, gaps=[gap])
            continue
        print('START', p, flush=True)
        with exact(p, current) as bundle:
            if p == 'si':
                specs, segments = packets(p, bundle, inputs, windows)
                keys = [cfg.contract for cfg, _, _ in specs]
                check(len(keys) == 11 and len(set(keys)) == 9, 'RECHECK_SI')
                # The original Su Bing physical evidence and audit require one contiguous segment
                # per contract. Do not concatenate the interrupted legs or count them twice.
                result['missing'][p] = dict(
                    status='EXECUTION_UNSUPPORTED', reason='REPEATED_PHYSICAL_SEGMENTS',
                    segments=segments, factors=read(DATA / 'inputs' / 'si.json'),
                    files=[(c.contract, pkt.slice_hash, cost.snapshot()) for c, pkt, cost in specs])
                print('REPEATED', p, len(keys), len(set(keys)), flush=True)
                continue
            result['manifests'][p] = read(DATA / 'inputs' / (p + '.json'))
            loaded = load(p, bundle, result)
            specs, segments, rank, minutes, _ = loaded
            owners, opens, _ = verify.calendar(p, specs, segments, rank, None)
            result['verified'][p] = dict(minutes=verify.minute_proof(p, specs, owners, opens, minutes),
                                         interest=add.validate_oi(loaded))
            print('CHECKED', p, result['verified'][p], flush=True)
    check(len({v['days'] for v in result['sources'].values()}) == 1, 'DATE_IDENTITY')
    old.market.seal(LOCK, encode(result).encode())
    print('TRANSFER_READY', digest(result), sorted(locked(digest(result))['manifests']), flush=True)


def locked(pin):
    result = read(LOCK)
    check(digest(result) == pin and set(result['sources']) == set(PRODUCTS)
          and set(result['verified']) == set(result['manifests']) == {'ps', 'lc', 'sh'}
          and set(result['missing']) == {'sm', 'si'}, 'TRANSFER_LOCK')
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('action', choices=('prepare', 'freeze', 'gap'))
    parser.add_argument('--native', action='store_true')
    args = parser.parse_args()
    with localcontext() as ctx:
        ctx.prec = 28
        if args.action == 'gap':
            sm_gap()
        elif args.action == 'prepare':
            prepare()
            sessions()
            sm_gap()
        else:
            if not args.native:
                from app.api.workstation_settings import PLUS, PROFILE, profile
                from app.runtime_handover import runtime_directory
                values, _ = profile(runtime_directory() / PROFILE)
                exe = values['GUIYI_BACKTEST_PLUS_PYTHON']
                os.execve(exe, [exe, '-B', '-u', __file__, '--native', *sys.argv[1:]],
                          {**os.environ, **{k: values[k] for k in PLUS}, 'V5_API_LIB': sysconfig.get_path('purelib')})
            import hdf5plugin  # noqa: F401
            freeze(Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']))
