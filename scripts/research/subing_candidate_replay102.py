"""Replay the sealed JM15 Rank59 account with five entry-only trend variants."""

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from decimal import Decimal
from hashlib import sha256
from multiprocessing import get_context

from scripts.research import subing_adaptive_verify81 as verifier
from scripts.research import subing_original_quarter89 as quarter
from scripts.research import subing_original_replay89 as prior


base, chain = prior.base, prior.chain
read, store, wire, digest = prior.read, prior.store, prior.wire, prior.digest
OUTPUT = chain.ROOT / 'output/subing-candidate-102'
PLAN = '2657d8fffeaab4fd30cb9d74c4dcc92934fb8611ddfda2f766ae38f198b39068'
VERSION = 'subing_candidate102_jm15_trend_accounts_v1'
VETO = 'CANDIDATE102_TREND_VETO'
VERSIONS = ('V0', 'V1', 'V2', 'V3', 'V4')
TICKS = (1, 2)
SCOPE = dict(first='2023-01-03', last='2026-03-31', days=783, minutes=270720,
             switches=9, crossings=1379, rank59_requests=341, initial_cash=1000000)


def check(ok, code):
    if not ok:
        raise ValueError('CANDIDATE102_' + code)


def protocol():
    raw = (chain.ROOT / 'docs/research/subing-candidate-replay102.md').read_bytes()
    head, sep, _ = raw.partition('\n## 结果\n'.encode())
    check(sep and sha256(head).hexdigest() == PLAN, 'PLAN')
    prior.protocol()


class Replay(base.Replay):
    directory = OUTPUT
    protocol = PLAN
    version = VERSION


def openings(rows):
    return [row for row in rows if row['action'].startswith('OPEN_')]


def key(row):
    return row['contract'], row['side'], row['at']


def validate_trend(rows, witnesses):
    check(rows.keys() == witnesses.keys(), 'TREND_SCOPE')
    for stamp, baseline in rows.items():
        witness = witnesses[stamp]
        allow = witness['allow']
        check(stamp == baseline['at'] and stamp.tzinfo is not None
              and key(witness) == key(baseline) and witness['source'] == baseline['source']
              and stamp < witness['confirmed_at'] == baseline['confirmed_at'], 'TREND_IDENTITY')
        check(allow.keys() == set(VERSIONS) and all(type(x) is bool for x in allow.values())
              and allow['V0'] and (not allow['V3'] or allow['V2'])
              and (not allow['V4'] or allow['V2']), 'TREND_PERMISSION')


def filtered_rows(rows, witnesses, version):
    """Produce a sealed technical stream before any account examines an entry."""
    effective = {}
    for stamp, row in rows.items():
        if row['action'].startswith('OPEN_') and not witnesses[stamp]['allow'][version]:
            evidence = digest((row['evidence'], PLAN, version, witnesses[stamp]))
            row = dict(row, action='DO_NOT_OPEN', reason=VETO, evidence=evidence)
        effective[stamp] = row
    return effective


def prepare():
    protocol()
    q = chain.h.prepare(market_only=True)
    execution, physical, _ = q
    days = sorted(execution.rank1_by_day)
    check((str(days[0]), str(days[-1]), len(days), len(execution.minutes)) ==
          (SCOPE['first'], SCOPE['last'], SCOPE['days'], SCOPE['minutes']), 'MARKET_SCOPE')
    print('sealed market loaded', flush=True)
    baseline_bundle = base.signal_inputs(q, chain.PROBE)
    rows, scale, original_proof = baseline_bundle
    controls = {t: read(prior.OUTPUT / 'accounts', prior.PINS[t]) for t in TICKS}
    check(len(rows) == SCOPE['crossings'] and len(openings(rows.values())) == SCOPE['rank59_requests']
          and all(book['scale'] == scale and book['proof'] == original_proof
                  and book['signal_decisions'] == wire(list(rows.values())) for book in controls.values()),
          'RANK59_CONTROL')
    print('sealed Rank59 signals reproduced', flush=True)

    from scripts.research import subing_candidate_trend102 as trend

    check(trend.VERSIONS == VERSIONS, 'TREND_VERSIONS')
    witnesses = trend.build(q)
    validate_trend(rows, witnesses)
    market = dict(snapshot=execution.sources['snapshot'], physical={k: p.identity for k, p in physical.items()})
    trend_pin = store(OUTPUT / 'trend', dict(protocol=PLAN, policy=trend.POLICY, market=market,
                                             rows=[witnesses[stamp] for stamp in rows])).stem
    bundles = {'V0': baseline_bundle}
    for version in VERSIONS[1:]:
        effective = filtered_rows(rows, witnesses, version)
        seal = store(OUTPUT / 'signals', dict(protocol=PLAN, arm=chain.PROBE, original=chain.original.SEALED,
                     geometry=chain.h.rank.POLICY, scale=scale, rows=list(effective.values()))).stem
        bundles[version] = effective, scale, seal
    print(f'trend {trend_pin}', flush=True)
    return q, bundles, controls, trend_pin, trend.POLICY, market


def same_market(report, baseline, ticks):
    fixed = ('arm', 'costs', 'terms', 'factors', 'window', 'minute_count', 'scale', 'discipline',
             'management_policy', 'fee_factor', 'slippage_ticks')
    check(all(report[k] == baseline[k] for k in fixed) and not report['withheld']
          and report['slippage_ticks'] == ticks and Decimal(report['fee_factor']) == 1, 'SAME_MARKET')
    check(len(report['daily']) == SCOPE['days']
          and all(all(a[k] == b[k] for k in ('at', 'day', 'settlement'))
                  for a, b in zip(report['daily'], baseline['daily'], strict=True)), 'DAILY_SCOPE')
    check(len(report['switches']) == SCOPE['switches']
          and all(all(a[k] == b[k] for k in ('at', 'previous', 'current'))
                  for a, b in zip(report['switches'], baseline['switches'], strict=True)), 'ROLL_SCOPE')


def check_applications(report, expected):
    check(report['signal_decisions'] == wire(list(expected.values()))
          and report['signals'] == digest(report['signal_decisions']), 'SIGNAL_STREAM')
    admitted = openings(report['signal_decisions'])
    check(len(admitted) == len(report['preflight']) == len(report['attempts']), 'APPLICATION_COUNT')
    for row, attempt, review in zip(admitted, report['attempts'], report['preflight'], strict=True):
        check(key(row) == key(attempt) == key(review) and row['frequency'] == '15m'
              and row['geometry'] == 'NEAR' and row['range_reason'] == base.discipline.P17
              and row['action'] == 'OPEN_' + row['side']
              and row['confirmed_at'] == attempt['known_at'] == review['known_at']
              and row['evidence'] == attempt['evidence'], 'APPLICATION_IDENTITY')


def build(prepared, pair):
    q, bundles, controls, trend_pin, trend_policy, _ = prepared
    version, ticks = pair
    bundle = bundles[version]
    baseline = controls[ticks]
    cls = base.Replay if version == 'V0' else Replay
    run = cls(q, chain.PROBE, ticks, bundle)
    run.mode = prior.VERSION if version == 'V0' else VERSION
    policy = (prior.VERSION, prior.PLAN) if version == 'V0' else (VERSION, PLAN, version, trend_policy, trend_pin)
    run.policy = ':'.join((*policy, quarter.POLICY, prior.prior.VERSION, prior.prior.PLAN, run.policy))
    prior.manager.install(run)
    quarter.install(run)
    check(quarter.POLICY in run.policy and prior.manager.POLICY in run.policy and not run.book.tape
          and run.book.policy.initial_cash == SCOPE['initial_cash'], 'EMPTY_BOOK')
    report = chain.h.c.audited_report(run.drive())
    report.update(protocol=prior.PLAN if version == 'V0' else PLAN, proof=run.proof, management_policy=quarter.POLICY,
                  discipline=base.discipline.PLAN, preflight=run.reviews, fee_factor=Decimal(1), slippage_ticks=ticks,
                  dif_overrides=run.dif_overrides, quarter_reviews=run.quarter_reviews)
    report = wire(report)
    same_market(report, baseline, ticks)
    check_applications(report, bundle[0])
    if version == 'V0':
        check(report == baseline, 'V0_ACCOUNT_PARITY')
    else:
        check(report['run_id'] != baseline['run_id'], 'ACCOUNT_ALIAS')
    report.update(candidate_protocol=PLAN, candidate_version=version, entry_gate=trend_pin,
                  baseline=prior.PINS[ticks])
    pin = store(OUTPUT / 'accounts', report).stem
    print(f'{version} {ticks} {pin} {report["settled_net"]}', flush=True)
    restore = verifier.restore_native(read(OUTPUT / 'accounts', pin), q[0], ticks)
    check(restore['minutes'] == SCOPE['minutes'] and restore['fills'] == len(report['fills']), 'RESTORE')
    print(f'{version} {ticks} restored', flush=True)
    return dict(pin=pin, run=report['run_id'], restoration=restore, signal=report['signals'],
                proof=report['proof'], applications=len(report['attempts']),
                vetoes=SCOPE['rank59_requests'] - len(report['attempts']),
                outcomes=Counter(row['status'] for row in report['attempts']))


# Forked workers inherit the fixed read-only input once instead of serializing the minute archive.
_PREPARED = None


def _work(pair):
    return build(_PREPARED, pair)


def study(workers):
    global _PREPARED
    _PREPARED = prepare()
    pairs = [(version, ticks) for version in VERSIONS for ticks in TICKS]
    try:
        if workers == 1:
            results = list(map(_work, pairs))
        else:
            with ProcessPoolExecutor(max_workers=workers, mp_context=get_context('fork')) as pool:
                results = list(pool.map(_work, pairs))
    finally:
        trend_pin, trend_policy, market = _PREPARED[3:]
        _PREPARED = None
    check(len({r['run'] for r in results}) == len({r['pin'] for r in results}) == len(pairs), 'RUN_ALIAS')
    compare = {v: {t: r for (version, t), r in zip(pairs, results, strict=True) if version == v} for v in VERSIONS}
    for branch in compare.values():
        a, b = (branch[t] for t in TICKS)
        check(all(a[k] == b[k] for k in ('signal', 'proof', 'applications', 'vetoes')), 'COST_AFFECTED_SIGNAL')
    accounts = {v: {t: branch[t]['pin'] for t in TICKS} for v, branch in compare.items()}
    restoration = {v: {t: branch[t]['restoration'] for t in TICKS} for v, branch in compare.items()}
    return store(OUTPUT, dict(protocol=PLAN, version=VERSION, scope=SCOPE, market=market, trend=trend_pin,
                              trend_policy=trend_policy, accounts=accounts, baseline=prior.PINS,
                              restoration=restoration, execution=compare)).stem


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workers', type=int, choices=range(1, 11), default=4)
    print(study(parser.parse_args().workers), flush=True)
