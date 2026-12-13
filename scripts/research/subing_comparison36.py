"""Pair closed rounds by original decision time, including missed trades due to shared state."""
from collections import Counter
from decimal import Decimal as D
from itertools import pairwise

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_candidate36 as files
from scripts.research import subing_joint36 as engine
from scripts.research.subing_original_entry_study import _checked

KEYS = ('base', 'candidate', 'aligned')
JOINT = '8dd32be7cf35ed6e29f475e93051e4be8818069574e680fbd88136ce27f2dfdd'
AUDIT = 'd7ca0c23334900f21056abbc8d67c5e31e71117b80a944a0d065cfcd9709daf7'


def attribute(run):
    return _attribute_closed(run, 71)


def _attribute_closed(run, expected_signals):
    totals = run['summary']
    if any(totals[k] for k in ('terminal_quantity', 'terminal_pending_open', 'terminal_pending_exit')):
        raise ValueError('COMPARISON36_NOT_FLAT')
    rounds = {r['round_id']: r for r in run['rounds']}
    events = {e['decision_id']: e for e in run['account']['account']['order_events']}
    rows = {}
    for c in run['candidates']:
        state, amount = c['result'], D(0)
        if 'request_id' in c:
            event = events[c['request_id']]
            if event['status'] == 'FILLED':
                r = rounds.pop(c['request_id'])
                if r['side'] != c['side'] or r['contract'] != engine.CONTRACT:
                    raise ValueError('COMPARISON36_ROUND')
                state, amount = 'FILLED', D(r['gross']) - D(r['fees'])
            elif event['status'] == 'REJECTED':
                state = event['reason']
            else:
                raise ValueError('COMPARISON36_REQUEST')
        key = (c['at'], c['side'], c['source'])
        if key in rows:
            raise ValueError('COMPARISON36_DUPLICATE')
        rows[key] = dict(action=c['action'], outcome=state, net=amount)
    if (rounds or len(rows) != expected_signals or sum(r['net'] for r in rows.values()) != D(totals['final_equity_change'])
            or sum(r['outcome'] == 'FILLED' for r in rows.values()) != len(run['rounds'])):
        raise ValueError('COMPARISON36_INCOMPLETE')
    return rows


def compare(old, new):
    if tuple(old) != tuple(new):
        raise ValueError('COMPARISON36_UNPAIRED')
    changes, impact = [], Counter()
    for key, a in old.items():
        b = new[key]
        if a == b or (a['outcome'] == b['outcome'] == 'NO_ADMISSION'):
            continue
        origin = 'admission' if a['action'] != b['action'] else 'account_path'
        delta = b['net'] - a['net']
        impact[origin] += delta
        changes.append(dict(at=key[0], side=key[1], before=a, after=b, origin=origin, delta=delta))
    return dict(changes=changes, impact=impact, delta=sum(impact.values()))


def report():
    bundles = _checked(files.OUT / 'joint' / (JOINT + '.json'), JOINT)
    audit = _checked(files.OUT / 'audit' / (AUDIT + '.json'), AUDIT)
    if audit['input_sha256'] != JOINT or bundles['policy'] != engine.POLICY:
        raise ValueError('COMPARISON36_PROVENANCE')
    reports = bundles['accounts']
    outcomes = {}
    for key in KEYS:
        run, check = reports[key], audit['accounts'][key]
        if (run['key'] != key or run['source_policies']['entry'] != engine.ENTRY_POLICIES[key]
                or check['input_sha256'] != payload_hash(run) or check['reconciled'] is not True
                or run['market_sha256'] != reports['base']['market_sha256']):
            raise ValueError('COMPARISON36_UNVERIFIED')
        outcomes[key] = attribute(run)
    pairs = {a + '_to_' + b: compare(outcomes[a], outcomes[b]) for a, b in pairwise(KEYS)}
    return _wire(dict(plan=files.PLAN_SHA, joint=JOINT, audit=AUDIT, pairs=pairs))


if __name__ == '__main__':
    result = report()
    print(files.store(result, 'comparison'))
    for name, pair in result['pairs'].items():
        print(name, pair['impact'], pair['delta'])
