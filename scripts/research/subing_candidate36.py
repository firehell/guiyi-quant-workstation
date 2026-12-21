"""Candidate 02. Filter pre-existing admissions with two strictly earlier physical EMA slopes."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_original_entry28 import _prior_market
from scripts.research import subing_candidate35 as history

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'output/subing-original-evidence-36'
PLAN = ROOT / 'docs/research/subing-candidate-36-protocol.md'
PLAN_SHA = 'b73c685732956c95023fc05cdb790e02ea5291aa2c08a337cb8f6481052ca884'
TAPE = '78626ab440b9359ff99bd3104b1f2dd02dba1e2b6c46a5580f6fd16cd932439e'
POLICY = 'subing_candidate02_jm15_prior20_median_30m_60m_aligned_v1'
UPPER = ('30m', '60m')


def align(row, facts):
    """A gate on real requests only. No action or fill can be created by the filter."""
    m = facts.market
    if ((m.product, m.contract, m.frequency, facts.basis) != ('jm', 'JM2605', '15m', 'EMA21')
            or (row['at'], row['side'], row['crossing'], row['source']) !=
               (m.bar_end, facts.side, m.height, m.source)
            or facts.side not in ('LONG', 'SHORT') or m.confirmed_at < m.bar_end):
        raise ValueError('CANDIDATE36_ALIGNMENT_IDENTITY')
    choice = row['candidate']
    expected = 'OPEN_' + facts.side
    if choice.startswith('OPEN_') and choice != expected:
        raise ValueError('CANDIDATE36_ACTION_SIDE')
    visible = _prior_market(facts) or {}
    proof = {freq: dict(at=p.bar.bar_end, confirmed_at=p.bar.confirmed_at, slope=p.slope,
                        source=p.bar.source_identity)
             for freq, p in visible.items() if freq in UPPER}
    if choice != expected:
        action, reason = choice, 'NO_PRIOR_ADMISSION'
    elif set(proof) != set(UPPER):
        action, reason = 'WAIT_EVIDENCE', 'MISSING_PRIOR_COMPLETION'
    elif any((1 if facts.side == 'LONG' else -1) * p['slope'] <= 0 for p in proof.values()):
        action, reason = 'DO_NOT_OPEN', 'UPPER_NOT_ALIGNED'
    else:
        action, reason = choice, 'BOTH_UPPERS_ALIGNED'
    return dict(row, candidate=action), dict(at=m.bar_end, side=facts.side, before=choice, after=action,
                                            reason=reason, upper=proof)


def evaluated():
    if sha256(PLAN.read_bytes()).hexdigest() != PLAN_SHA:
        raise ValueError('CANDIDATE36_PLAN_DRIFT')
    rows = history.signals()
    if payload_hash(rows) != TAPE:
        raise ValueError('CANDIDATE36_TAPE_DRIFT')
    # This producer checks the session calendar and both exact predecessor endpoints per upper period.
    market = history.candidate.original.risk.OpeningDisciplineReplay()
    facts = history.candidate.original.prior._inputs(market.work)
    return tuple(align(row, frame) for row, (frame, _) in zip(rows, facts, strict=True))


def signals():
    return [row for row, _ in evaluated()]


def report():
    rows, checks = zip(*evaluated(), strict=True)
    return _wire(dict(policy=POLICY, plan=PLAN_SHA, prior=TAPE, signal_hash=payload_hash(rows),
                      counts=Counter(r['reason'] for r in checks), decisions=checks, independent_score=None))


def store(data, folder):
    raw = json.dumps(data, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':')).encode()
    path = OUT / folder / (sha256(raw).hexdigest() + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as handle:
            handle.write(raw)
    if path.read_bytes() != raw:
        raise ValueError('CANDIDATE36_OUTPUT_DRIFT')
    return path


if __name__ == '__main__':
    result = report()
    print(store(result, 'signals'), result['counts'], result['signal_hash'])
    for r in result['decisions']:
        if r['reason'] != 'NO_PRIOR_ADMISSION':
            print(r['at'], r['side'], r['after'], *(v['slope'] for v in r['upper'].values()))
