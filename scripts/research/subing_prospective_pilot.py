"""Exercise only one fixed, already disclosed historical input through native Backtest Center."""
from decimal import Context, localcontext
import os
import sys

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_prospective as plan
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import TICKS, study

prior = plan.prior
run = prior.run
WINDOWS = ('forward',)
PILOT = ('forward', 'i')
FIELDS = ('window', 'product', 'start', 'end', 'rank', 'segments', 'engine', 'physical_contracts',
          'minutes', 'risk_minutes', 'factors', 'files', 'preopen', 'interest', 'availability_policy',
          'money_policy', 'position_policy', 'receipt_policy', 'add', 'holding', 'entry', 'filters',
          'selected', 'prefixes', 'arm', 'ticks', 'slippage_ticks', 'variant')


def fills(body):
    # Native trade and order numbers are assigned by the engine on each run.
    return [{k: v for k, v in row.items() if k not in {'native_order_id', 'native_trade_id', 'signal_id'}}
            for row in body['native_fills']]


def reconcile(record, stats, archived, stats_before):
    body = record['result']['report']
    check(stats['run_id'] != stats_before['run_id'] and fills(body) == fills(archived)
          and body['native_settlements'] == archived['native_settlements']
          and body['dated_cost_profiles'] == archived['dated_cost_profiles']
          and plan.metrics.daily(body, stats) == plan.metrics.daily(archived, stats_before)
          and prior.audit.account(stats) == dict(prior.audit.account(stats_before), run_id=stats['run_id']),
          'PILOT_PARITY')


def execute(w, p, inputs, loader, pin, tables, dry):
    check((w, p) == PILOT and pin == plan.verify(), 'PILOT_SCOPE')
    folder = plan.OUTPUT / 'historical' / w / p
    check(folder.resolve() == folder, 'PILOT_PATH')
    if not dry:
        folder.mkdir(parents=True, exist_ok=True)
    base, streams, cuts, points = run.engine.frame(w, p, inputs, loader, run.derive)
    modules = plan.account_pins()
    rows, proofs = streams['hour'], streams['proofs']
    evidence = digest(dict(rows=proofs, prefixes=cuts['proofs'], window=w, product=p))
    check(evidence == tables[w]['1'][plan.TRIAL]['checks'][p]['evidence'], 'PILOT_EVIDENCE')
    candidate = prior.surge.transform(rows, proofs, cuts['hour'], plan.TRIAL)
    prior.verify_surge(rows, candidate[0], proofs, plan.TRIAL)
    receipts = []
    for arm, source in plan.SOURCES.items():
        events, prefixes = (rows, cuts['hour']) if arm == plan.BASE else candidate
        chosen = run.engine.select(inputs, events)
        run.prior.policy.routes(events, chosen)
        frozen = dict(base, study=plan.VERSION, study_protocol=pin, arm=arm, parent=plan.PARENT,
                      purpose='HISTORICAL_REHEARSAL_ONLY', entry=['60m'], holding=run.control.VERSION,
                      prefixes=prefixes, filters=digest(events), entry_evidence=evidence,
                      receipt_policy=run.lab.first.settle.VERSION, add=study.execution.add.VERSION,
                      modules=dict(base['modules'], **prior.surge.identity()['pins']))
        frozen['input_sha256'] = digest(frozen)
        for tick in TICKS:
            before, archived, stats_before = plan.read(tables, w, p, arm, tick)
            snap = dict(study.old.snapshot(frozen, 'daily', tick, chosen),
                        decision_policy=plan.VERSION + '_' + arm, position_policy=plan.POSITION)
            check(all(snap[k] == before[k] for k in FIELDS)
                  and before['modules'].items() <= snap['modules'].items() <= modules.items()
                  and pin == plan.verify(), 'PILOT_INPUT')
            if dry:
                print('INPUT_CHECK', w, p, arm, tick, flush=True)
                continue
            with localcontext(Context(prec=28)):
                item = run.engine.one(folder, inputs, points, snap, events, chosen, source.build)
            record, stats = prior.audit.read(folder, item)
            reconcile(record, stats, archived, stats_before)
            receipts.append(dict(item, arm=arm, tick=tick, reference=stats_before['run_id']))
            print('PARITY', w, p, arm, tick, stats['days'], stats['fills'], flush=True)
    if not dry:
        check(plan.verify() == pin and len({r['run_id'] for r in receipts}) == 4, 'PILOT_COMPLETE')
        proof = dict(protocol=pin, runs=receipts, status='HISTORICAL_REHEARSAL_ONLY')
        study.old.original.seal(folder / f'verified-{digest(proof)}.json', proof)
        print(proof['status'], digest(proof))


def dispatch(window, product, current, dry):
    check((window, product) == PILOT, 'PILOT_SCOPE')
    pin, tables = plan.verify(), plan.archive()
    run.lab.dispatch(window, product, current,
                     lambda w, p, inputs, loader: execute(w, p, inputs, loader, pin, tables, dry))


if __name__ == '__main__':
    run.engine.launch(sys.modules[__name__])
