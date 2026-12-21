"""Single-variable A27 ablation on completed JM2605 windows. No owner labels."""
from collections import Counter
from decimal import Decimal as D
from fractions import Fraction
from hashlib import sha256

from scripts.research import subing_adaptive_evaluation as evaluation
from scripts.research import subing_adaptive_learning41 as study
from scripts.research import subing_adaptive_window40 as window

PLAN = 'a3dfd06503fd9b1d730413b4b28ced98099aab760a085a320708cedb5eafdca6'
POLICY = 'subing_adaptive43_05b_current_15m_close_vs_strict_prior_30m_ema21_v1'
AT_AVERAGE = 'A27_ADJACENT_UPPER_CLOSE_AT_AVERAGE'


def price_action(row, opening):
    previous = row['action']
    if row['side'] != 'SHORT':
        return previous, None
    upper = row['upper']
    if not upper:
        if previous == 'OPEN_SHORT':
            raise ValueError('PRICE43_UPPER_MISSING')
        return previous, None
    delta, slope = D(upper['prior_delta']), D(upper['slope'])
    current = D(upper['current_delta'])
    residual = abs(delta - 10*slope)
    if (residual > D('0.0000105') or not study._at(upper['at']) <= study._at(upper['known_at']) < study._at(row['at'])
            or D(upper['upper_close'])-D(upper['upper_ema']) != delta
            or D(upper['current_close'])-D(upper['upper_ema']) != current):
        raise ValueError('PRICE43_UPPER_IDENTITY')
    reason = row['base_reason']
    if reason not in study.GEOMETRY_REASONS | {study.A27, AT_AVERAGE}:
        return previous, residual
    if (reason == study.A27) != (delta > 0) or (reason == AT_AVERAGE) != (delta == 0):
        raise ValueError('PRICE43_A27_BINDING')
    if current >= 0:
        return ('DO_NOT_OPEN' if current > 0 else 'WAIT_EVIDENCE'), residual
    if delta < 0:
        return previous, residual
    ratio = Fraction(row['ratio'])
    if ratio < 0:
        raise ValueError('PRICE43_RATIO')
    action = 'OPEN_SHORT' if ratio <= Fraction(1, 2) else 'DO_NOT_OPEN' if ratio >= 2 else 'WAIT_EVIDENCE'
    return study.qualify_entry(action, opening), residual


def run_window(batch):
    prepared, gate, market, baseline, audit, run, frames, causal, source, facts, upper = study._window(batch)
    tape = study.decision_tape(frames, causal, source=source, facts_by_at=facts, upper_rows=upper, opening=gate.review)
    if study.payload_hash(study._actions(tape, 'action')) != baseline['action_sha256']:
        raise ValueError('PRICE43_REFERENCE')
    ledger = []
    for row in tape:
        opening = gate.review(row['at'], side=row['side'], frequency='15m')
        if opening.reason != row['range_reason']:
            raise ValueError('PRICE43_OPENING')
        action, residual = price_action(row, opening)
        ledger.append(dict({k: row[k] for k in study.ACTION_KEYS}, price05b=action, residual=residual,
                           reason=row['base_reason'], upper=row['upper'], ratio=row['ratio']))
    revised, proof = run(prepared, gate, study._actions(ledger, 'price05b'), key='price05b',
                         signal_hash=study.payload_hash(ledger), market=market, entry_policy=POLICY)
    left, right = evaluation.evaluate(baseline, audit), evaluation.evaluate(revised, proof)
    changes = Counter(row['action']+'->'+row['price05b'] for row in ledger if row['price05b'] != row['action'])
    return dict(changes=dict(changes), decisions=ledger, run=revised, proof=proof, metrics=right,
                paired=evaluation.paired(left, right), control=left['account_sha256'])


def report():
    study.check_plan()
    if sha256((study.ROOT / 'docs/research/subing-adaptive-price43.md').read_bytes()).hexdigest() != PLAN:
        raise ValueError('PRICE43_PLAN')
    return study._wire(dict(protocol=PLAN, entry=POLICY, independent_score=None,
                            windows={str(b): run_window(b) for b in (36,37,40)}))


if __name__ == '__main__':
    result = report()
    print(window.store(result, 'price43'))
    for key, row in result['windows'].items():
        print(key, row['changes'], row['metrics']['entries'], row['metrics']['net'], row['paired']['net_change'])
