"""Development windows only. Keep entry, management and data-quality effects separate."""
from dataclasses import replace
from decimal import Decimal as D
from functools import lru_cache
from hashlib import sha256
import os
import sys

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_evolve_amount as amount, subing_evolve_engine as engine
from scripts.research import subing_evolve_management as management, subing_evolve_near as near
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_history import PRIOR, hour, index
from scripts.research.subing_evolve_engine import study

ROOT = index.ROOT
WINDOWS = study.WINDOWS
ARMS = ('near', *management.ARMS, 'amount')
VERSION = 'subing_evolve_dev_v1'


def protocol():
    section = index.PLAN.read_bytes().split('\n## 开发试验'.encode(), 1)[1]
    return sha256(section.split('\n## 结果'.encode(), 1)[0]).hexdigest()


def identity():
    return dict(study_protocol=protocol(), audit=study.old.audit_pins(), prior=PRIOR, pins=dict(
        hour.pins(), **engine.pins([__file__, amount.__file__, near.__file__, management.__file__])))


@lru_cache(maxsize=4)
def parent(window, product, arm):
    check(window in WINDOWS and product in study.PRODUCTS and arm in ('rules', 'price'), 'SCOPE')
    return hour.parent(window, product, arm)


def derive(inputs, raw, points, labels):
    check(labels, 'DEV_LABELS')
    streams = study.rules.produce(inputs[-1], raw, points, labels)
    rows = near.derive(inputs[-1], raw, points, labels)
    line = amount.derive(inputs, streams['price'])
    for e in line:
        amount.verify(e)
    return dict(near=rows, **{arm: streams['rules'] for arm in management.ARMS}, amount=line)


def freeze(base, arm, rows, cuts, chosen):
    prior = parent(base['window'], base['product'], 'price' if arm == 'amount' else 'rules')
    check(prior['reference_input'] == base['reference_input'] and prior['interest'] == base['interest'],
          'DEV_INPUT')
    if arm in management.ARMS:
        check(prior['filters'] == digest(rows) and prior['selected'] == digest(list(chosen.values())),
              'ENTRY_CHANGED')
    frozen = dict(base, study=VERSION, study_protocol=protocol(), arm=arm, prior=PRIOR, prefixes=cuts,
                  filters=digest(rows), entry=['15m', '30m', '60m'], parent_input=prior['input_sha256'],
                  modules=dict(base['modules'], **identity()['pins']), receipt_policy=prior['receipt_policy'],
                  holding=management.VERSION + '_' + arm if arm in ('protect', 'early') else prior['holding'],
                  add=management.VERSION + '_add' if arm == 'add' else prior['add'])
    if arm == 'amount':
        frozen.update(price=prior['input_sha256'], vwap=amount.VERSION)
    frozen['input_sha256'] = digest(frozen)
    return frozen


def snapshot(frozen, events, chosen, arm, ticks):
    check(frozen['window'] in WINDOWS and frozen['study'] == VERSION and frozen['prior'] == PRIOR
          and frozen['arm'] == arm in ARMS and ticks in engine.TICKS and frozen['filters'] == digest(events)
          and frozen['study_protocol'] == protocol()
          and frozen['input_sha256'] == digest({k: v for k, v in frozen.items() if k != 'input_sha256'}),
          'DEV_INPUT')
    return dict(study.old.snapshot(frozen, 'daily', ticks, chosen), decision_policy=VERSION + '_' + arm,
                position_policy=management.VERSION + '_add' if arm == 'add' else 'conditional_one_lot_and_rebreak_v1')


def build(inputs, points, snap, events, chosen):
    if snap['arm'] not in management.ARMS:
        return study.build(inputs, points, snap, events, chosen)
    specs, segments, rank, minutes, physical = inputs
    uid, ticks = digest(snap), snap['ticks']
    legs = [(replace(c, initial_capital=D('1000000'), slippage_ticks=ticks,
                     strategy_id=snap['decision_policy']), p, cost) for c, p, cost in specs]
    cfg = replace(legs[0][0], end=legs[-1][0].end)
    run = management.Run(cfg, uid, legs, {c.contract: t for c, _, t in legs}, segments, rank, snap, lambda _: None)
    run.policy = management.Policy(uid, legs, physical, chosen, ticks, points, snap['arm'])
    run.schedule, run.filters, run.minutes, run.applications = chosen, events, minutes, []
    return run


def dispatch(window, product, current, dry):
    def action(w, p, inputs, labels, loader):
        if dry:
            base, streams, cuts, _ = engine.frame(w, p, inputs, loader, derive)
            for arm, rows in streams.items():
                selected = engine.select(inputs, rows)
                frozen = freeze(base, arm, rows, cuts[arm], selected)
                for tick in engine.TICKS:
                    snapshot(frozen, rows, selected, arm, tick)
            print('INPUT_CHECK', w, p, flush=True)
        else:
            engine.execute(sys.modules[__name__], w, p, inputs, loader, build)
    study.old.original.dispatch(window, product, current, action)


if __name__ == '__main__':
    engine.launch(sys.modules[__name__])
