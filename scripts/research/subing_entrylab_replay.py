"""Backtest Center only. Bind each matched cost pair to the same eligible parent stream."""
from hashlib import sha256
import os
import sys

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_signals as entries, subing_entrylab_holding as holding
from scripts.research import subing_evolve_settle as settle, subing_evolve_engine as engine
from scripts.research.subing_course_market import check

study = engine.study
WINDOWS = study.WINDOWS
ARMS = entries.ARMS
derive = entries.derive
ROOT = study.old.ROOT / 'output/subing-entrylab-20261223'
PLAN = study.old.ROOT / 'docs/research/subing-entrylab.md'
VERSION = 'subing_entrylab_v1'


def protocol():
    header, _ = PLAN.read_bytes().split('\n## 结果'.encode(), 1)
    return sha256(header).hexdigest()


def identity():
    fields = settle.identity()
    fields['study_protocol'] = protocol()
    fields['pins'].update(engine.pins([__file__, entries.__file__, holding.__file__]))
    return fields


def original(e):
    if 'entry_check' not in e:
        return e
    return {k: v for k, v in dict(e, reason='PASS', action='OPEN').items() if k != 'entry_check'}


def freeze(base, arm, rows, cuts, chosen):
    prior = settle.dev.parent(base['window'], base['product'], 'rules')
    check(prior['reference_input'] == base['reference_input'] and prior['interest'] == base['interest']
          and prior['filters'] == digest([original(e) for e in rows]), 'ENTRY_PARENT')
    frozen = dict(base, study=VERSION, study_protocol=protocol(), arm=arm, prior=settle.dev.PRIOR,
                  prefixes=cuts, filters=digest(rows), entry=['15m', '30m', '60m'],
                  parent_input=prior['input_sha256'], modules=dict(base['modules'], **identity()['pins']),
                  receipt_policy=settle.VERSION, holding=holding.VERSION if arm == 'trail' else prior['holding'],
                  add=prior['add'])
    frozen['input_sha256'] = digest(frozen)
    return frozen


def snapshot(frozen, events, chosen, arm, ticks):
    check(frozen['window'] in WINDOWS and frozen['study'] == VERSION and frozen['prior'] == settle.dev.PRIOR
          and frozen['arm'] == arm in ARMS and ticks in engine.TICKS and frozen['filters'] == digest(events)
          and frozen['study_protocol'] == protocol() and frozen['receipt_policy'] == settle.VERSION
          and frozen['holding'] == (holding.VERSION if arm == 'trail' else study.execution.holding.VERSION)
          and frozen['add'] == study.execution.add.VERSION
          and all(frozen['modules'][k] == v for k, v in identity()['pins'].items())
          and frozen['input_sha256'] == digest({k: v for k, v in frozen.items() if k != 'input_sha256'}),
          'ENTRY_SNAPSHOT')
    return dict(study.old.snapshot(frozen, 'daily', ticks, chosen), decision_policy=VERSION + '_' + arm,
                position_policy='conditional_one_lot_and_rebreak_v1')


def dispatch(window, product, current, dry):
    def action(w, p, inputs, labels, loader):
        if not dry:
            engine.execute(sys.modules[__name__], w, p, inputs, loader, holding.build)
            return
        base, streams, cuts, _ = engine.frame(w, p, inputs, loader, derive)
        for a, rows in streams.items():
            chosen = engine.select(inputs, rows)
            frozen = freeze(base, a, rows, cuts[a], chosen)
            for tick in engine.TICKS:
                snapshot(frozen, rows, chosen, a, tick)
            print('CHECK', w, p, a, len(chosen), flush=True)
    study.old.original.dispatch(window, product, current, action)


if __name__ == '__main__':
    engine.launch(sys.modules[__name__])
