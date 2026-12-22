"""Offline JM V5 + ATR attribution. No strategy registration or live writes."""
import argparse
from bisect import bisect_left
from dataclasses import replace
from datetime import date, datetime, timedelta
from decimal import Decimal, localcontext
from hashlib import sha256
import json
import os
from pathlib import Path
import sys
import sysconfig

from app.backtest_center.codec import digest, encode
from scripts.research.subing_jm_atr import OUTPUT, RUNS, WINDOWS, read_account

ROOT = OUTPUT / 'subing-attribution-20261222'
HISTORY = OUTPUT / 'jm-v5-oos-20261222'
AT = datetime.fromisoformat


def check(ok, reason):
    if not ok:
        raise ValueError('ATR_REVIEW_' + reason)


def pin(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def reference(window, ticks):
    uid = RUNS[window][ticks - 1]
    read_account(window, ticks)
    return read(OUTPUT / WINDOWS[window][0] / (uid + '.json'))


def terms(contract, packet, expected):
    from app.backtest_center.plus_costs import _minimum_order_bounds, _verify_order_budgets
    from scripts.research.subing_v5_transfer import TransferCosts

    path = HISTORY / f'{contract}-terms.json'
    check(pin(path) == expected[2] and expected[:2] == [contract, packet.slice_hash], 'TERMS')
    data = read(path)
    rows = {date.fromisoformat(x['trading_date']): x for x in data['rows']}
    active = {d: rows[d] for d in packet.days}
    check(digest(list(active.values())) == expected[3], 'DATES')
    bounds = {d: _minimum_order_bounds(x, data['limits'], contract, d) for d, x in active.items()}
    _verify_order_budgets(contract, active, data['limits'], data['reporting'], '15m',
                          minimum_market_bounds=bounds, verified_sessions=packet.sessions)
    costs = TransferCosts(path, expected[2], expected[3], active, active, contract,
                          'jm_2022_rqdata_physical_research_v1',
                          (data['source'], data['notice'], data['report_source']), {},
                          quantity_limits={d: (1, 50, 50) for d in active}, minimum_market_bounds=bounds)
    costs.verify_unchanged()
    return costs


def load_history(bundle, snapshot):
    from app.backtest_center.plus_inputs import NativeConfig, preflight
    from scripts.research import subing_v5_batch as batch, subing_v5_transfer as transfer
    from guiyi_quant.subing_original_risk27 import TICK

    proof = snapshot['universe']
    plan = read(HISTORY / 'selection.json')
    check(digest(plan) == proof['uid'] and proof['market'] == read(HISTORY / 'inputs/jm.json')
          and proof['rank'] == digest(plan['rank']), 'SELECTION')
    specs = []
    for raw, expected in zip(plan['legs'], proof['files'], strict=True):
        cfg = NativeConfig.from_effective(raw)
        sessions = {k: v for k, v in plan['sessions'].items() if raw['warmup_start'] <= k <= raw['end']}
        packet = preflight(cfg, bundle, sessions=sessions)
        specs.append((cfg, packet, terms(cfg.contract, packet, expected)))
    minutes, cal, physical, pins = batch.attach('jm', proof, specs, plan['rank'], directory=HISTORY,
                                                expected_days=242)
    check(pins == proof['minutes'] and len(minutes) == 82650, 'MINUTES')
    stop = max(x.execution.bar.bar_end for x in minutes.values()) + TICK
    candidates = transfer.events(physical, specs, stop=stop)
    check(digest(list(candidates.values())) == proof['signals'], 'SIGNALS')

    def build(uid, ticks, selected):
        from scripts.research import subing_original_quarter89 as quarter, subing_original_management84 as manager
        return transfer.decisions(uid, 'jm', ticks, cal, physical, selected, quarter, manager)

    return specs, plan['segments'], plan['rank'], minutes, physical, transfer.entry_schedule(candidates, 'V5'), build


def load_development(bundle, snapshot):
    from app.backtest_center.subing_jm_native import DecisionState
    from scripts.research import subing_jm_v257 as jm, subing_original_replay89 as ref
    from scripts.research import subing_original_quarter89 as quarter

    specs, _, segments, rank, proof = jm.inputs(bundle)
    check(all(snapshot[k] == v for k, v in proof.items()), 'DEVELOPMENT_INPUTS')
    q, signals, minutes = jm.prepare(specs, rank)

    def build(uid, ticks, selected):
        policy = ref.base.Replay(q, ref.chain.PROBE, ticks, signals)
        ref.manager.install(policy)
        quarter.install(policy)
        del policy.minutes
        policy.book = DecisionState(uid, policy.book.policy, calendar=policy.book.calendar)
        return policy

    initial = build(RUNS['development'][0], 1, {})
    candidates, _ = jm.schedule(initial, specs, 'V5')
    return specs, segments, rank, minutes, initial.physical, candidates, build


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('window', choices=WINDOWS)
    parser.add_argument('--native', action='store_true')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if not args.native:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        settings, _ = profile(runtime_directory() / PROFILE)
        exe = settings['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe, [exe, '-B', '-u', __file__, '--native', *sys.argv[1:]],
                  {**os.environ, **{k: settings[k] for k in PLUS}, 'V5_API_LIB': sysconfig.get_path('purelib')})
    sys.path.append(os.environ['V5_API_LIB'])
    import hdf5plugin  # noqa: F401
    from app.backtest_center.plus_bundle_access import bundle_access
    bundle = Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE'])
    if args.window == 'development':
        bundle = bundle.parent / '.guiyi-plus-step2-20261203-9j9bq2bb' / 'bundle'
    with bundle_access(bundle), localcontext() as ctx:
        ctx.prec = 28
        load = load_history if args.window == 'holdout' else load_development
        inputs = load(bundle, reference(args.window, 1)['snapshot'])
        print('VERIFIED', args.window, len(inputs[3]), len(inputs[5]), flush=True)
        if not args.check:
            execute(args.window, *inputs)


def classify(signal, prefix):
    """The prior range never includes the current close. No bar after t is accessible."""
    at, side = AT(signal['at']), signal['side']
    trend = {'LONG': 'TREND_UP', 'SHORT': 'TREND_DOWN'}[side]
    check(at.utcoffset() is not None and AT(signal['known60']) < at and len(prefix) == 5, 'CLOCK')
    current = prefix[-1]
    ends = [AT(r['bar_end']) for r in prefix]
    check(ends == sorted(set(ends)) and ends[-1] == at and current['phase'] == 'OWNED'
          and all(r['completed'] and r['quality'] == 'VERIFIED' and r['epoch'] == current['epoch']
                  and end <= AT(r['confirmed_at']) <= at + timedelta(seconds=2)
                  for r, end in zip(prefix, ends, strict=True))
          and all(AT(r['confirmed_at']) < at for r in prefix[:-1]), 'PREFIX')
    high = max(Decimal(r['high']) for r in prefix[:-1])
    low = min(Decimal(r['low']) for r in prefix[:-1])
    close = Decimal(current['close'])
    volume, previous = Decimal(current['volume']), Decimal(prefix[-2]['volume'])
    check(0 < low <= high and close > 0 and min(volume, previous) >= 0, 'BAR')
    return dict(trend=signal['state30'] == signal['state60'] == trend,
                expansion=volume > previous, breakout=close > high if side == 'LONG' else close < low,
                high=str(high), low=str(low), close=str(close), volume=str(volume), previous=str(previous),
                source=current['source'])


def evidence(ref, physical, original):
    applications, facts = {}, {}
    for record in ref['result']['report']['applications']:
        row = {k: v for k, v in record.items() if k != 'status'}
        at = AT(row['at'])
        check(row == original.get(at) and at not in applications, 'BASELINE')
        applications[at] = row
        part = physical[row['contract']]
        index = bisect_left(part.ends['15m'], at)
        facts[row['at']] = classify(row, part.data['15m'][index-4:index+1])
    return applications, facts


def allow(fact, test):
    both = fact['expansion'] and fact['breakout']
    return {'base': True, 'A': fact['trend'], 'B': both, 'AB': both and fact['trend']}[test]


def verify_baseline(actual, expected):
    def fills(result):
        keys = ('trading_day', 'contract', 'signal_bar_end', 'native_order_at', 'modeled_fill_at',
                'native_fill_at', 'direction', 'side', 'role', 'position_effect', 'price', 'quantity', 'fee')
        return [tuple(x[k] for k in keys) for x in result['report']['native_fills']]
    check(fills(actual) == fills(expected) and actual['equity'] == expected['equity']
          and actual['report']['applications'] == expected['report']['applications'], 'REPRODUCTION')


def replay(window, ticks, ref, test, inputs, selected, facts):
    from app.backtest_center import subing_jm_native as native
    from app.backtest_center.native_plus import run_engine
    from app.backtest_center.provenance import code_digest
    from app.backtest_center.rollover_identity import rollover_code_digest

    specs, segments, rank, minutes, build = inputs
    initial = Decimal('1000000')
    snap = dict(ref['snapshot'], study='jm_atr_review_v1', baseline=ref['run_id'], condition=test,
                runner=pin(__file__), adapter=pin(native.__file__), execution=code_digest('signed_futures'),
                rollover=rollover_code_digest(), evidence=digest(facts), selected=digest(list(selected.values())),
                decision_policy=ref['snapshot']['decision_policy'] + ':jm_atr_review_v1:' + test,
                modules={p.name: pin(p) for p in map(Path, (m.__file__ for name, m in list(sys.modules.items())
                         if name.startswith('scripts.research.subing_') and getattr(m, '__file__', None)))})
    uid = digest(snap)
    path = ROOT / window / (uid + '.json')
    if not path.exists():
        strategy = snap.get('strategy', 'subing15_V5')
        legs = [(replace(c, initial_capital=initial, slippage_ticks=ticks, strategy_id=strategy), p, cost)
                for c, p, cost in specs]
        cfg = replace(legs[0][0], end=legs[-1][0].end)
        account = native.SubingRun(cfg, uid, legs, {c.contract: cost for c, p, cost in legs},
                                   segments, rank, snap, lambda _: None)
        account.policy = build(uid, ticks, selected)
        account.schedule, account.minutes, account.applications = selected, minutes, []
        account.filters = facts
        result = run_engine(account)
        with path.open('x') as f:
            f.write(encode(dict(run_id=uid, snapshot=snap, result=result, result_sha256=digest(result))))
    data = read(path)
    result = data['result']
    check(digest(data['snapshot']) == data['run_id'] == uid and digest(result) == data['result_sha256'], 'RUN')
    check([{k: v for k, v in a.items() if k != 'status'} for a in result['report']['applications']]
          == list(selected.values()), 'APPLICATIONS')
    if test == 'base':
        verify_baseline(result, ref['result'])
    return data


def execute(window, specs, segments, rank, minutes, physical, original, build):
    from scripts.research.subing_atr_outcomes import diagnose
    from scripts.research import subing_original_quarter89, subing_original_management84  # noqa: F401
    directory = ROOT / window
    directory.mkdir(parents=True, exist_ok=True)
    results = []
    for ticks in (1, 2):
        ref = reference(window, ticks)
        applications, facts = evidence(ref, physical, original)
        for test in ('base', 'A', 'B', 'AB'):
            selected = {at: r for at, r in applications.items() if allow(facts[r['at']], test)}
            print('START', window, ticks, test, len(selected), flush=True)
            with localcontext() as ctx:
                ctx.prec = 28
                data = replay(window, ticks, ref, test, (specs, segments, rank, minutes, build), selected, facts)
            result = data['result']
            summary = diagnose(window, ticks, result, specs)
            dd = result['summary']['metrics']['max_drawdown']['value']
            summary.update(condition=test, run=data['run_id'], applications=len(selected), drawdown=dd)
            print('RESULT', test, ticks, summary['summary'], dd, flush=True)
            results.append(summary)
    target = directory / ('comparison-' + digest(results) + '.json')
    if not target.exists():
        with target.open('x') as f:
            f.write(encode(results))
    check(read(target) == results, 'OUTPUT')
    print(target.name)


if __name__ == '__main__':
    main()
