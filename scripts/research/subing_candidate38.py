"""Paired calendar-end admission study on the two already-open JM2605 archives."""

from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_joint36 as joint
from scripts.research import subing_joint37 as followup
from scripts.research import subing_joint_audit36 as audit
from scripts.research import subing_joint_audit37 as plus
from scripts.research import subing_comparison36 as pairs
from scripts.research import subing_original_timing38 as timing
from scripts.research.subing_review37 import checked

ROOT = Path(__file__).resolve().parents[2]
PLAN = '196c9ae5ff00b95e2ee6a50e2d2fa24d2aff0912dc97fb4ec2b58076701b296b'
POLICY = 'subing_jm2605_joint38_timed_v1'
ENTRY = 'subing_candidate03_jm15_half_median_same_session_v1'
ARCHIVES = {36: pairs.JOINT, 37: plus.JOINT}


def screen(row, sessions):
    """Decide from the completed crossing and calendar alone, before accessing execution prices."""
    at = row['at']
    spans = [(start, end) for start, end in sessions if start < at <= end]
    if len(spans) != 1 or at.utcoffset() is None:
        raise ValueError('C38_SIGNAL_SESSION')
    end = spans[0][1]
    if at < end < at + timedelta(minutes=1):
        raise ValueError('C38_INCOMPLETE_MINUTE')
    deny = at == end and row['action'] == joint.OPEN[row['side']]
    return (dict(row, action='DO_NOT_OPEN') if deny else dict(row)), end


def _window(batch):
    if batch == 36:
        prepared = joint.ledger.longs._prepared()
        gate = joint.OpeningDisciplineReplay(data=joint.shorts.archive.old.previous.archive._archive())
        signals = tuple(joint.inputs.signals())
        actions = joint._choices(signals, 'base')
        market = audit.center.checked_market()
    elif batch == 37:
        frozen = followup._load()
        prepared, gate = followup._prepare(frozen)
        signals = followup.decisions(frozen, gate)
        actions = tuple(dict(at=r['at'], side=r['side'], action=r['base'], range_reason=r['range_reason'],
                             source=r['source'], last_reference=r['last_reference']) for r in signals)
        market = plus.market(gate.data, plus._read('plus', plus.PLUS))
    else:
        raise ValueError('C38_WINDOW')
    old = checked(batch, 'joint', ARCHIVES[batch])['accounts']
    if (payload_hash(actions) != old['base']['action_sha256']
            or payload_hash(signals) != old['base']['input_signal_sha256']
            or gate.data[-1] != old['base']['market_sha256']):
        raise ValueError('C38_ARCHIVE_DRIFT')
    return prepared, gate, actions, old, market


class _Timed(joint._Joint):
    def __init__(self, prepared, gate, actions, key):
        self._initialize(prepared, gate.data, actions, key, joint.longs._physical_crosses(prepared),
                         gate, POLICY, long_factory=timing.TimedLongReplay)


def _run(prepared, gate, actions, key, original):
    run = _Timed(prepared, gate, actions, key).drive()
    report = joint._account_report(run, policy=POLICY, scope=original['scope'],
                                   input_hash=original['input_signal_sha256'], applied_hash=run.digest,
                                   entry_policy=joint.REFERENCE_POLICY if key == 'timed' else ENTRY,
                                   long_policy=timing.POLICY)
    report.update(long_b19=_wire(run.long.b19), long_timing=_wire(run.long.timing),
                  long_checks=_wire(run.long.timing_checks))
    return report


def _diagnose(prepared, actions, ends, paths):
    """Post-run evidence only. Never pass the following minute into screen()."""
    bars = [m.execution.bar for m in prepared[2]]
    following = {bar.bar_end: nxt for bar, nxt in zip(bars, bars[1:])}
    rows = []
    for row, end in zip(actions, ends, strict=True):
        at, side = row['at'], row['side']
        key = (at.isoformat(), side, row['source'])
        current = prepared[3][at]['15m'][1]
        close, ema = D(current['close']), D(str(current['ema']))
        after = following.get(at)
        gap = None
        if after:
            if (after.physical_contract != joint.CONTRACT or after.bar_end <= at
                    or (after.bar_end - at > timedelta(minutes=1)) != (at == end)):
                raise ValueError('C38_FOLLOWING_CLOCK')
            direction = 1 if side == 'LONG' else -1
            gap = dict(next_end=after.bar_end, next_open=after.open, next_close=after.close,
                       directional_open_change=(after.open-close)*direction,
                       next_open_opposes_ema=(after.open-ema)*direction < 0)
        rows.append(dict(at=at, side=side, session_end=end, boundary=at == end, close=close, ema=ema,
                         source=row['source'], posthoc=gap, accounts={k: v[key] for k, v in paths.items()}))
    return rows


def day_drawdown(proof, start):
    peak, drawdown = D(start), D(0)
    for day in proof['days']:
        equity = D(day['close_equity'])
        peak = max(peak, equity)
        drawdown = max(drawdown, peak - equity)
    return drawdown


def replay(batch):
    if sha256((ROOT / 'docs/research/subing-candidate-38-protocol.md').read_bytes()).hexdigest() != PLAN:
        raise ValueError('C38_CHANGED_PROTOCOL')
    prepared, gate, actions, old, market = _window(batch)
    index, clocks = gate.work.index, gate.data[1]
    screened, ends = zip(*(screen(row, clocks[index[row['at']].execution.bar.trading_day]['15m'].sessions)
                           for row in actions), strict=True)
    witness = audit._physical_witnesses(market, gate.data)
    reports, proofs = {}, {}
    for key, rows in [('timed', actions), ('candidate03', screened)]:
        report = _run(prepared, gate, rows, key, old['base'])
        proof = audit._reconcile(report, market, *witness)
        proof['day_close_drawdown'] = str(day_drawdown(proof, report['summary']['initial_equity']))
        reports[key], proofs[key] = report, proof
    runs = {**old, **reports}
    if len({run['run_id'] for run in runs.values()}) != len(runs):
        raise ValueError('C38_RUN_IDENTITY')
    paths = {name: pairs._attribute_closed(run, len(actions)) for name, run in runs.items()}
    analysis = _diagnose(prepared, actions, ends, paths)
    comparisons = {}
    for left, right in [('base', 'timed'), ('timed', 'candidate03')]:
        diff = pairs.compare(paths[left], paths[right])
        if diff['delta'] != (D(runs[right]['summary']['final_equity_change'])
                              - D(runs[left]['summary']['final_equity_change'])):
            raise ValueError('C38_ACCOUNT_DELTA')
        comparisons[left + '_to_' + right] = diff
    return _wire(dict(plan=PLAN, batch=batch, prior=ARCHIVES[batch], accounts=reports, audits=proofs,
                      filtered=sum(a != b for a, b in zip(actions, screened, strict=True)),
                      comparisons=comparisons, diagnostics=analysis))


def store(report):
    raw = json.dumps(report, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()
    path = ROOT / 'output/subing-original-evidence-38/joint' / (sha256(raw).hexdigest() + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as stream:
            stream.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('C38_REPORT_DRIFT')
    return path


if __name__ == '__main__':
    for batch in ARCHIVES:
        result = replay(batch)
        print(store(result), result['filtered'], flush=True)
        for key, run in result['accounts'].items():
            print(key, run['summary'], result['audits'][key]['day_close_drawdown'], flush=True)
