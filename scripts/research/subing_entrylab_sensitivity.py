"""Post-hoc development only. No access to history, transfer or prospective results."""
from hashlib import sha256
import os
import sys

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_replay as first, subing_relearn_hour as hour
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import study

engine, holding = first.engine, first.holding
ROOT = first.ROOT / 'sensitivity'
WINDOWS = first.WINDOWS
ARMS = ('wide', 'hour', 'trail')
VERSION = 'subing_entrylab_sensitivity_v1'
PARENT = '14d98081bb2c666ae6708a2d1f772361049113b02c7aeb797a9205abba6d357f'


def identity():
    fields = first.identity()
    fields['pins'].update(engine.pins([__file__]))
    plan, _ = first.PLAN.read_bytes().split('\n### 研究发现'.encode(), 1)
    return dict(fields, study_protocol=sha256(plan).hexdigest(), parent=PARENT)


def derive(inputs, raw, points, labels):
    check(labels, 'DEVELOPMENT_ONLY')
    rows = first.derive(inputs, raw, points, labels)
    restricted = hour.restrict(rows['force'])
    return dict(wide=rows['impulse'], hour=restricted, trail=restricted)


def freeze(base, arm, rows, cuts, chosen):
    w, p = base['window'], base['product']
    check(w in WINDOWS and p in study.PRODUCTS and arm in ARMS, 'SENSITIVITY_SCOPE')
    prior = first.settle.dev.parent(w, p, 'rules')
    check(prior['reference_input'] == base['reference_input'] and prior['interest'] == base['interest']
          and prior['filters'] == digest([first.original(e) for e in rows]), 'ORIGINAL_INPUT')
    fields = identity()
    frozen = dict(base, study=VERSION, parent_input=prior['input_sha256'], parent=PARENT, arm=arm,
                  study_protocol=fields['study_protocol'], filters=digest(rows), prefixes=cuts,
                  entry=['15m', '30m', '60m'] if arm == 'wide' else ['60m'],
                  holding=prior['holding'] if arm == 'hour' else holding.VERSION, add=prior['add'],
                  modules=dict(base['modules'], **fields['pins']), receipt_policy=first.settle.VERSION)
    frozen['input_sha256'] = digest(frozen)
    return frozen


def snapshot(frozen, events, chosen, arm, ticks):
    fields = identity()
    check(frozen['study'] == VERSION and frozen['window'] in WINDOWS and frozen['arm'] == arm in ARMS
          and frozen['parent'] == PARENT and frozen['study_protocol'] == fields['study_protocol']
          and frozen['holding'] == (study.execution.holding.VERSION if arm == 'hour' else holding.VERSION)
          and frozen['add'] == study.execution.add.VERSION and frozen['receipt_policy'] == first.settle.VERSION
          and frozen['entry'] == (['15m', '30m', '60m'] if arm == 'wide' else ['60m'])
          and all(s['frequency'] in frozen['entry'] for s in chosen.values()) and ticks in engine.TICKS
          and all(frozen['modules'][k] == v for k, v in fields['pins'].items())
          and digest(events) == frozen['filters'] and frozen['input_sha256'] ==
          digest({k: v for k, v in frozen.items() if k != 'input_sha256'}), 'SENSITIVITY_INPUT')
    return dict(study.old.snapshot(frozen, 'daily', ticks, chosen), decision_policy=VERSION + '_' + arm,
                position_policy='conditional_one_lot_and_rebreak_v1')


def build(inputs, points, snap, events, chosen):
    run = holding.build(inputs, points, snap, events, chosen)
    policy = run.policy
    if snap['arm'] == 'wide':
        policy.managers = {k: holding.Trail(p, policy.book, policy.managed, 'daily', points[k])
                           for k, p in inputs[-1].items()}
    check(all(isinstance(m, holding.Trail) == (snap['arm'] != 'hour')
              for m in policy.managers.values()), 'HOLDING_IDENTITY')
    return run


def dispatch(window, product, current, dry):
    check(not dry, 'SENSITIVITY_RUN_ONLY')

    def action(w, p, inputs, labels, loader):
        engine.execute(sys.modules[__name__], w, p, inputs, loader, build)
    study.old.original.dispatch(window, product, current, action)


if __name__ == '__main__':
    engine.launch(sys.modules[__name__])
