"""Dispatch the preregistered JM study to Backtest Center. No local matching or accounting."""
import argparse
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import sys

from app.backtest_center.codec import digest, encode
from app.backtest_center.errors import BacktestError
from app.backtest_center.native_plus import run_engine
from app.backtest_center.native_strategy import strategy_for
from app.backtest_center.plus_bundle_access import bundle_access
from app.backtest_center.plus_costs import DatedCosts
from app.backtest_center.plus_inputs import NativeConfig, preflight
from app.backtest_center.provenance import code_digest
from app.backtest_center.rollover_identity import rollover_code_digest
from app.backtest_center.rollover_native import NativeRollover
from app.backtest_center.rollover_trial import _require

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'output/newow-jm60-five'
DB = Path.home() / '.local/state/guiyi/backtest-center/research.sqlite3'
SOURCE = dict(trend='05cd623f11a848ffa029eddf2738a9d5', oscillation='0faaab3d59504c249759f24ed6c04b64',
              dual_fusion='e0d00f5c912149b8892eb8be80f2b759')
START, END = '2025-10-13', '2026-10-09'


def inputs(name, bundle):
    with closing(sqlite3.connect(DB.as_uri() + '?mode=ro', uri=True)) as db:
        identity, original, result_sha = db.execute(
            "select submission_identity,snapshot,result_digest from bt_runs where run_id=? and status='SUCCEEDED'",
            (SOURCE[name],)).fetchone()
    proof = json.loads(identity)['selection_proof']
    snapshot = json.loads(original)
    rank = [r for r in proof['rank1_proof'] if START <= r['trading_day'] <= END]
    _require(len(rank) == 241 and digest(proof['rollover']) == snapshot['input_sha256'], 'JM_SOURCE_CHANGED')
    segments, specs, terms, frozen = [], [], {}, []
    for seg, source in zip(proof['segments'], proof['rollover']['legs'], strict=True):
        if seg['end'] < START or seg['start'] > END:
            continue
        segment = dict(seg, start=max(START, seg['start']), end=min(END, seg['end']))
        segments.append(segment)
        raw = dict(source['config'], start=segment['start'], end=min(END, source['config']['end']))
        config = NativeConfig.from_effective(raw)
        strategy = strategy_for('newow_' + name)
        _require(config.strategy_id == strategy.strategy_id and raw['profile_id'] == strategy.profile_id
                 and raw['formula_version'] == strategy.formula_version and config.signal_frequency == '60m'
                 and config.commission_multiplier == 1 and config.slippage_ticks == config.execution_delay_minutes == 0
                 and config.initial_capital == 100000 and not config.minimum_order_size, 'JM_CONTRACT_CHANGED')
        packet = preflight(config, bundle)
        costs = DatedCosts.load(None, config.contract, tuple(packet.days), signal_frequency='60m',
                                verified_sessions=packet.sessions)
        files = {**packet.snapshot()['data_files'], config.contract + '.dated_cost_profile.json': costs.artifact_sha256}
        _require(all(snapshot['data_files'][k] == v for k, v in files.items()), 'JM_DATA_CHANGED ' + ','.join(k for k,v in files.items() if snapshot['data_files'][k] != v))
        specs.append((config, packet, costs))
        terms[config.contract] = costs
        frozen.append(dict(config=raw, files=files, market=packet.slice_hash, costs=costs.rows_sha256))
    _require(list(terms) == ['JM2601', 'JM2605', 'JM2609', 'JM2701'], 'JM_SEGMENTS_CHANGED')
    return specs, terms, segments, rank, dict(source_run=SOURCE[name], source_digest=result_sha, inputs=frozen,
                                              rank1_digest=digest(rank), physical_contracts=list(terms),
                                              engine=specs[0][1].snapshot()['engine'])


def execute(name, group):
    bundle = Path(os.environ['GUIYI_BACKTEST_PLUS_BUNDLE']).parent / '.guiyi-plus-previous'
    with bundle_access(bundle):
        specs, terms, segments, rank, snapshot = inputs(name, bundle)
        cls = NativeRollover
        if group != 'C':
            from app.backtest_center import newow_jm60_study as study
            cls = study.ExtendRun if group == 'D' else study.TouchRun
            snapshot['policy_sha256'] = sha256(Path(study.__file__).read_bytes()).hexdigest()
        slip = int(group == 'E1')
        specs = [(replace(c, slippage_ticks=slip), p, t) for c, p, t in specs]
        config = replace(specs[0][0], end=specs[-1][0].end)
        snapshot.update(input_sha256=digest(snapshot['inputs']), group=group, strategy=name, slippage_ticks=slip,
                        code=code_digest(config.strategy_id), rollover_code=rollover_code_digest(),
                        runner=sha256(Path(__file__).read_bytes()).hexdigest(), study='jm60-five-v1')
        run_id = digest(snapshot)
        out = OUT / (run_id + '.json')
        if out.is_file():
            saved = json.loads(out.read_bytes())
            _require(saved['result_sha256'] == digest(saved['result']) and digest(saved['snapshot']) == run_id,
                     'JM_RESULT_CHANGED')
        else:
            run = cls(config, run_id, specs, terms, segments, rank, snapshot, lambda _: None)
            result = run_engine(run)
            saved = dict(run_id=run_id, snapshot=snapshot, result=result, result_sha256=digest(result))
            OUT.mkdir(parents=True, exist_ok=True)
            with out.open('x') as f:
                f.write(encode(saved))
        print(name, group, run_id, saved['result']['summary']['metrics'], flush=True)


if __name__ == '__main__':
    if '--native' not in sys.argv:
        from app.api.workstation_settings import PLUS, PROFILE, profile
        from app.runtime_handover import runtime_directory
        values, _ = profile(runtime_directory() / PROFILE)
        exe = values['GUIYI_BACKTEST_PLUS_PYTHON']
        os.execve(exe, [exe, '-u', __file__, '--native', *sys.argv[1:]],
                  {**os.environ, **{k: values[k] for k in PLUS}})
    parser = argparse.ArgumentParser()
    parser.add_argument('--native', action='store_true')
    parser.add_argument('name', choices=SOURCE)
    parser.add_argument('groups', nargs='+', choices=['C', 'D', 'E', 'E1'])
    args = parser.parse_args()
    for key in args.groups:
        try:
            execute(args.name, key)
        except BacktestError as exc:
            sys.exit(exc.code)
