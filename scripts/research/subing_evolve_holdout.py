"""One fixed family. Do not inspect earnings until the complete paired matrix has reconciled."""
import os
import sys

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_evolve_history as history, subing_evolve_engine as engine
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_history import hour, index
from scripts.research import subing_evolve_coverage as coverage

ROOT = index.ROOT
WINDOWS = ('history',)
ARMS = ('rules', 'resonance')
PIN = 'c8b094b4da1d8215fa88975d7dd9dc22b91c1570d0b11be6f313b98c5e13167b'
study = hour.study


def identity():
    return dict(pins=dict(hour.pins(), **engine.pins([__file__, history.__file__, index.__file__, coverage.__file__])),
                study_protocol=index.protocol(), audit=study.old.audit_pins(), cohort=PIN)


def derive(inputs, raw, points, labels):
    # Neither of the two frozen rules uses the optional 20-product shortlist.
    streams = study.rules.produce(inputs[-1], raw, points, labels)
    return {a: hour.restrict(streams[a]) for a in ARMS}


def freeze(base, arm, rows, cuts, chosen):
    frozen = dict(base, study=hour.VERSION, holding=study.execution.holding.VERSION,
                  entry=['60m'], study_protocol=hour.protocol(), arm=arm, add=study.execution.add.VERSION,
                  receipt_policy='native_staged_completed_ema_guard_v1', prefixes=cuts, filters=digest(rows),
                  holdout=index.protocol(), cohort=PIN, modules=dict(base['modules'], **identity()['pins']))
    frozen['input_sha256'] = digest(frozen)
    return frozen


def snapshot(frozen, events, chosen, arm, ticks):
    check(frozen['window'] == 'history' and frozen['holdout'] == index.protocol() and frozen['cohort'] == PIN
          and arm in ARMS and (frozen['start'], frozen['end']) == (index.START, index.END),
          'EXACT_SCOPE')
    return hour.snapshot(frozen, events, chosen, arm, ticks)


def dispatch(window, product, current, dry):
    from scripts.research.subing_evolve_coverage import exact
    lock = history.locked(PIN)
    check(product in lock['manifests'], 'INSUFFICIENT_' + product)
    with exact(product, current) as bundle:
        inputs = history.load(product, bundle, lock)
        spec = sys.modules[__name__]
        if dry:
            base, streams, cuts, _ = engine.frame(window, product, inputs, history, derive)
            for arm in ARMS:
                rows = streams[arm]
                chosen = engine.select(inputs, rows)
                frozen = freeze(base, arm, rows, cuts[arm], chosen)
                for ticks in engine.TICKS:
                    snapshot(frozen, rows, chosen, arm, ticks)
            print('INPUT_CHECK', product, index.DAYS, flush=True)
        else:
            engine.execute(spec, window, product, inputs, history)


if __name__ == '__main__':
    engine.launch(sys.modules[__name__])
