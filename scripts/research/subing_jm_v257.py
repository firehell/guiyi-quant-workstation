"""Dispatch the JM 15m V2/V5/V7 research accounts through Backtest Center only."""
import argparse
from contextlib import closing
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys
import sysconfig

from app.backtest_center.codec import digest, encode
from app.backtest_center.native_plus import run_engine
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import NativeConfig, preflight
from app.backtest_center.rollover_trial import _require
from app.backtest_center.provenance import code_digest
from app.backtest_center.rollover_identity import rollover_code_digest
from scripts.research.newow_jm60_five import DB, ROOT

OUT = ROOT / 'output/subing-jm-v257'
SOURCE = 'ac121057c29a4db09cf223844667d91a'
START, END = '2023-01-03', '2026-03-31'
SIGNALS = '65f3d1b0018b6bb4cd1d9ff0bdc3d63f15f9f9024370ef28977658802bbf51cc'


def inputs(bundle):
    with closing(sqlite3.connect(DB.as_uri() + '?mode=ro', uri=True)) as db:
        identity, original, result_sha = db.execute(
            "select submission_identity,snapshot,result_digest from bt_runs where run_id=? and status='SUCCEEDED'",
            (SOURCE,)).fetchone()
    proof = json.loads(identity)['selection_proof']
    snapshot = json.loads(original)
    rank = [r for r in proof['rank1_proof'] if START <= r['trading_day'] <= END]
    _require(len(rank) == 783 and digest(proof['rollover']) == snapshot['input_sha256'], 'JM_SOURCE_CHANGED')
    segments, specs, terms, frozen = [], [], {}, []
    for seg, source in zip(proof['segments'], proof['rollover']['legs'], strict=True):
        if seg['end'] < START or seg['start'] > END:
            continue
        segment = dict(seg, start=max(START, seg['start']), end=min(END, seg['end']))
        segments.append(segment)
        raw = dict(source['config'], start=segment['start'], end=min(END, source['config']['end']))
        config = NativeConfig.from_effective(raw)
        _require(config.product == 'jm' and config.signal_frequency == '15m' and config.commission_multiplier == 1
                 and config.execution_delay_minutes == 0 and not config.minimum_order_size, 'JM_CONTRACT_CHANGED')
        packet = preflight(config, bundle)
        costs = DatedCosts.load(None, config.contract, tuple(packet.days), signal_frequency='15m',
                                verified_sessions=packet.sessions)
        files = {**packet.snapshot()['data_files'], config.contract + '.dated_cost_profile.json': costs.artifact_sha256}
        _require(all(snapshot['data_files'][k] == v for k, v in files.items()), 'JM_DATA_CHANGED')
        _require(costs.quantity_limits and packet.days.keys() <= costs.quantity_limits.keys(), 'JM_LIMITS')
        specs.append((config, packet, costs))
        terms[config.contract] = costs
        frozen.append(dict(source_config=raw, files=files, market=packet.slice_hash, costs=costs.rows_sha256))
    _require(len(terms) == len(specs) == 10, 'JM_SEGMENTS_CHANGED')
    return specs, terms, segments, rank, dict(source_run=SOURCE, source_digest=result_sha, inputs=frozen,
                                              rank1_digest=digest(rank), physical_contracts=list(terms),
                                              engine=specs[0][1].snapshot()['engine'])


def prepare(specs, rank):
    from scripts.research import subing_original_replay89 as ref
    proof = ref.chain.read(ref.chain.OUTPUT/'signals', SIGNALS)
    rows = {datetime.fromisoformat(r['at']): dict(r, at=datetime.fromisoformat(r['at']),
            confirmed_at=datetime.fromisoformat(r['confirmed_at'])) for r in proof['rows']}
    q = ref.chain.h.prepare(market_only=True)
    _require({str(d): c for d, c in q[0].rank1_by_day.items()} ==
             {r['trading_day']: r['contract'] for r in rank}, 'JM_MAP')
    packets = {cfg.contract: packet for cfg, packet, _ in specs}
    minutes = {}
    for minute in q[0].minutes:
        b = minute.execution.bar
        native = packets[b.physical_contract].minutes[b.bar_end]
        _require(native.session.day == b.trading_day and
                 (native.open, native.high, native.low, native.close) == (b.open, b.high, b.low, b.close),
                 'JM_PRICE_MISMATCH_' + b.bar_end.isoformat())
        minutes[b.physical_contract, b.bar_end] = minute
    _require(len(minutes) == 270720, 'JM_INPUT_SCOPE')
    print('Verified', len(minutes), 'minutes', flush=True)
    return q, (rows, proof['scale'], SIGNALS), minutes


V2 = '8ddeb2f06a819a53c213a715466118170a911813dba7006de5ed26799f47d5d3'


def schedule(policy, specs, variant):
    from bisect import bisect_left
    from app.backtest_center.native_plus import AVAILABILITY
    from guiyi_quant.newow.trend_band import _page_average
    from scripts.research import subing_candidate_trend102 as trend
    from scripts.research.phase1_newow_prefix import group_signal_bars

    sealed = trend.AT
    path = ROOT / 'output/subing-candidate-102/signals' / (V2 + '.json')
    raw = path.read_bytes().strip()
    _require(sha256(raw).hexdigest() == V2, 'JM_V2_SEAL')
    applications = {sealed(r['at']): r for r in json.loads(raw)['rows'] if r['action'].startswith('OPEN_')}
    _require(len(applications) == 121, 'JM_V2_COUNT')
    result, filters = {}, []
    for cfg, packet, _ in specs:
        key = cfg.contract
        physical = policy.physical[key]
        histories = []
        for freq in ('30m', '60m'):
            history = trend._history(key, freq, physical.data[freq])
            histories.append(([bar.known for bar, _, _ in history], history))
        prices, times, colors = [], [], []
        for payload in group_signal_bars(packet.minutes, replace(cfg, signal_frequency='60m'), packet.slice_hash):
            bar = payload.bar.bar
            prices.append((float(bar.close) + float(bar.high) + float(bar.low)) / 3)
            if len(prices) >= 10:
                times.append(bar.bar_end + AVAILABILITY)
                colors.append('LONG' if float(bar.close) >= _page_average(tuple(prices[-10:])) else 'SHORT')
        owned = [sealed(r['bar_end']) for r in policy.segments[key][0].rows['15m'] if r['phase'] == 'OWNED']
        for i, origin in enumerate(owned):
            if origin not in applications:
                continue
            row = applications[origin]
            side = row['side']
            _require(key == row['contract'] and policy.rows[origin]['evidence'] == row['evidence']
                     and policy.rows[origin]['action'] == 'OPEN_' + side, 'JM_V2_IDENTITY')
            trace = dict(origin=origin.isoformat(), contract=key, side=side, checks=[], outcome='EXPIRED')
            filters.append(trace)
            for wait, at in enumerate(owned[i:i + (5 if variant == 'V7' else 1)]):
                if wait and at in policy.rows and policy.rows[at]['side'] != side:
                    trace['outcome'] = 'REVERSED'
                    break
                x, y = [trend._prior(*h, at) for h in histories]
                v2 = trend._allow(side, x[1].direction, y[1].direction, x[2].regime, y[2].regime, False)['V2']
                j = bisect_left(times, at) - 1
                _require(j >= 0 and (wait or v2), 'JM_TREND_PREFIX')
                signal = dict(origin=trace['origin'], at=at.isoformat(), contract=key, side=side, wait=wait,
                              known60=times[j].isoformat(), color=colors[j], v2=v2,
                              state30=x[2].regime, state60=y[2].regime)
                trace['checks'].append(signal)
                if v2 and (variant == 'V2' or (variant == 'V5' and side == 'LONG') or colors[j] == side):
                    _require(at not in result, 'JM_DUPLICATE')
                    result[at] = signal
                    trace['outcome'] = 'APPLY'
                    break
    _require(len(filters) == 121 and (variant != 'V5' or len(result) == 101), 'JM_SCOPE')
    return result, filters


def dispatch(args, specs, terms, segments, rank, snapshot, q, signals, minutes):
    from app.backtest_center import subing_jm_native as native
    from scripts.research import subing_original_replay89 as ref, subing_original_quarter89 as quarter
    variant, ticks = args.variant, args.ticks
    policy = ref.base.Replay(q, ref.chain.PROBE, ticks, signals)
    ref.manager.install(policy)
    quarter.install(policy)
    del policy.minutes
    if variant in ('V5_LONG', 'V5_SHORT'):
        both, filters = schedule(policy, specs, 'V5')
        events = {at: signal for at, signal in both.items() if signal['side'] == variant.removeprefix('V5_')}
    else:
        events, filters = schedule(policy, specs, variant)
    print(variant, ticks, 'applications', len(events), flush=True)
    cash = policy.book.policy.initial_cash
    specs = [(replace(cfg, initial_capital=cash, strategy_id='subing_jm15_' + variant,
                      slippage_ticks=ticks), packet, costs) for cfg, packet, costs in specs]
    config = replace(specs[0][0], end=specs[-1][0].end)
    snapshot.update(input_sha256=digest([snapshot['inputs'], SIGNALS, V2, filters, policy.source]),
                    variant=variant, strategy=config.strategy_id, slippage_ticks=ticks,
                    money_policy=dict(initial=str(cash), commission='dated', slippage_ticks=ticks),
                    decision_policy=policy.policy + ':jm15-v257-v1:' + variant,
                    availability_policy='completed_strict_before_plus_2s_native_next_bar_open',
                    signals=SIGNALS, v2=V2, market=policy.source,
                    execution=code_digest('luyao_mechanical'), rollover=rollover_code_digest(),
                    runner=sha256(Path(__file__).read_bytes()).hexdigest(),
                    adapter=sha256(Path(native.__file__).read_bytes()).hexdigest(),
                    research={name: sha256(Path(mod.__file__).read_bytes()).hexdigest()
                              for name, mod in list(sys.modules.items())
                              if name.startswith('scripts.research.subing_') and getattr(mod, '__file__', None)})
    run_id = digest(snapshot)
    out = OUT / (run_id + '.json')
    if out.exists():
        saved = json.loads(out.read_bytes())
        _require(digest(saved['snapshot']) == saved['run_id'] == run_id and
                 digest(saved['result']) == saved['result_sha256'], 'JM_RESULT_CHANGED')
        print('Verified existing', run_id)
        return
    policy.book = native.DecisionState(run_id, policy.book.policy, calendar=policy.book.calendar)
    run = native.SubingRun(config, run_id, specs, terms, segments, rank, snapshot, lambda _: None)
    run.policy, run.schedule, run.filters, run.minutes, run.applications = policy, events, filters, minutes, []
    print('Starting Plus', run_id, flush=True)
    result = run_engine(run)
    saved = dict(run_id=run_id, snapshot=snapshot, result=result, result_sha256=digest(result))
    OUT.mkdir(parents=True, exist_ok=True)
    with out.open('x') as f:
        f.write(encode(saved))
    print(variant, ticks, run_id, result['summary']['metrics'], flush=True)


def main(args):
    bundle = Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']).parent / '.guiyi-plus-previous'
    with bundle_access(bundle):
        specs, terms, segments, rank, snapshot = inputs(bundle)
        print('Verified', len(rank), 'days', flush=True)
        q, signals, minutes = prepare(specs, rank)
        for ticks in args.ticks:
            dispatch(argparse.Namespace(ticks=ticks, variant=args.variant), specs, terms, segments, rank,
                     snapshot.copy(), q, signals, minutes)


if __name__ == '__main__':
    if '--native' not in sys.argv:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        values, _ = profile(runtime_directory() / PROFILE)
        exe = values['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe, [exe, '-B', '-u', __file__, '--native', *sys.argv[1:]],
                  {**os.environ, **{k: values[k] for k in PLUS}, 'JM_API_LIB': sysconfig.get_path('purelib')})
    sys.path.append(os.environ['JM_API_LIB'])
    parser = argparse.ArgumentParser()
    parser.add_argument('--native', action='store_true')
    parser.add_argument('variant', choices=['V2', 'V5', 'V7', 'V5_LONG', 'V5_SHORT'])
    parser.add_argument('ticks', nargs='+', type=int, choices=[1, 2])
    main(parser.parse_args())
