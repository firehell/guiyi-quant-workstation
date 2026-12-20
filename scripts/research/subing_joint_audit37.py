"""Independently check physical quotes, fees and account paths against the local Plus inputs."""
from decimal import Decimal as D
from itertools import pairwise

from app.market_data.research_inputs import payload_hash
from scripts.research import subing_joint37 as replay
from scripts.research import subing_joint_audit36 as audit
from scripts.research import subing_comparison36 as comparison
from scripts.research import subing_original_center33 as center
from scripts.research import subing_window37 as window

PLUS = 'ec25ec2f8dff2498fafe3eaa70b486c0e2ce25d81dff61fda4e992755cb1ba48'
JOINT = '487364df028daa71fb71dc658d2aaca4f7db5e6989a6db4fa1bf1df5ed33d5ea'


def _read(folder, digest):
    return window.listing.prior.study._checked(window.OUTPUT / folder / (digest + '.json'), digest)


def market(data, native):
    minutes, clocks, _, _, hashes = data
    if (set(native['days']) != set(map(str, clocks)) or native['contract'] != window.CONTRACT
            or len(minutes) != 7125 or len(clocks) != 21):
        raise ValueError('AUDIT37_SCOPE')
    verified = center._verify_minutes(native, minutes, hashes)
    for minute in minutes:
        bar = minute.execution.bar
        terms = verified['days'][str(bar.trading_day)]
        if terms['terms']['contract'] != bar.physical_contract or D(terms['settle']) <= 0:
            raise ValueError('AUDIT37_TERMS')
    return verified


def verify(result, source, witness):
    if (result['input_sha256'] != replay.INPUT or result['plan'] != window.PLAN
            or result['policy'] != replay.POLICY or set(result['accounts']) != set(replay.KEYS)):
        raise ValueError('AUDIT37_INPUT')
    checks, outcomes = {}, {}
    for key in replay.KEYS:
        run = result['accounts'][key]
        if (run['source_policies']['entry'] != replay.shared.ENTRY_POLICIES[key]
                or not run['restart_reconciled'] or run['key'] != key
                or run['input_signal_sha256'] != payload_hash(result['signals'])
                or any((a['at'], a['side'], a[key], a['source']) != (b['at'], b['side'], b['action'], b['source'])
                       for a, b in zip(result['signals'], run['candidates'], strict=True))):
            raise ValueError('AUDIT37_STRATEGY')
        checks[key] = audit._reconcile(run, source, *witness)
        outcomes[key] = comparison._attribute_closed(run, len(result['signals']))
    pairs = {a + '_to_' + b: comparison.compare(outcomes[a], outcomes[b]) for a, b in pairwise(replay.KEYS)}
    return dict(input_sha256=JOINT, plus=PLUS, market=source['source'], accounts=checks, pairs=pairs)


def report():
    _, gate = replay._prepare(replay._load())
    source = market(gate.data, _read('plus', PLUS))
    return verify(_read('joint', JOINT), source, audit._physical_witnesses(source, gate.data))


if __name__ == '__main__':
    result = report()
    print(window.store(result, 'audit'))
    for key, row in result['accounts'].items():
        print(key, len(row['legs']), row['fees'], row['embedded_slippage'], row['final_equity'], row['max_drawdown'])
