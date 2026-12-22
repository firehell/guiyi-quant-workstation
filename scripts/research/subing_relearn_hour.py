"""Post-hoc sensitivity check. Rebuild the decision tape, drop short entries before arbitration."""
from decimal import Context, Decimal as D, localcontext
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_relearn_joint as joint, subing_relearn_replay as study
from scripts.research.subing_course_market import check

ARMS = ('rules', 'resonance', 'discretion')
VERSION = 'subing_hour_entry_v1'
ROOT = study.ROOT / 'hour'


def pins():
    path = Path(__file__)
    return dict(joint.pins(), **{path.name: sha256(path.read_bytes()).hexdigest()})


def protocol():
    text = (study.old.ROOT / 'docs/research/subing-relearn.md').read_text()
    _, tail = text.split('\n## 60 分钟独立开仓约定\n', 1)
    fixed, _ = tail.split('\n## 60 分钟结果', 1)
    return digest([joint.protocol(), fixed])


def restrict(events):
    check(all(e['frequency'] in ('15m', '30m', '60m') and (e['reason'] == 'PASS') == (e['action'] == 'OPEN')
              for e in events), 'HOUR_INPUT')
    return [dict(e, reason='HOUR_ONLY', action='SKIP', light=False)
            if e['frequency'] != '60m' and e['action'] == 'OPEN' else e for e in events]


def parent(window, product, arm):
    from scripts.research.subing_dynamic_report import unique_proof, read
    reader = joint if arm == 'discretion' else study
    path = reader.ROOT / window / product
    _, proof = unique_proof(path, window=window, product=product, pins=reader.pins(),
                            study_protocol=reader.protocol(), audit=study.old.audit_pins())
    check(len(proof['runs']) == 2 * len(reader.ARMS), 'HOUR_GROUP')
    original, _ = read(path, proof['runs'][2 * reader.ARMS.index(arm)])
    snap = original['snapshot']
    check(snap['arm'] == arm and snap['ticks'] == 1 and snap['window'] == window and snap['product'] == product
          and snap['study_protocol'] == reader.protocol(), 'HOUR_PARENT')
    return snap


def prepare(window, product, inputs, loader, ctx):
    labels, _, _, points = ctx
    base, raw = study.old.prepare(window, product, inputs, loader, 'daily', ctx)
    streams = study.rules.produce(inputs[-1], raw, points, labels)
    streams['discretion'] = joint.assess(inputs, streams['price'])['discretion']
    interest = study.validate_oi(inputs)
    reference = base.pop('input_sha256')
    base['modules'].update(pins())
    for arm in ARMS:
        source, original = parent(window, product, arm), streams[arm]
        check(source['reference_input'] == reference and source['filters'] == digest(original)
              and source['interest'] == interest, 'HOUR_SAME_INPUT')
        rows = restrict(original)
        prefixes = []
        for mark in source['prefixes']:
            prefix = [e for e in original if e['contract'] == mark['contract'] and e['trading_day'] <= mark['through']]
            cut = [e for e in rows if e['contract'] == mark['contract'] and e['trading_day'] <= mark['through']]
            check(len(prefix) == mark['events'] and digest(prefix) == mark['sha256']
                  and restrict(prefix) == cut, 'HOUR_PREFIX')
            prefixes.append(dict(mark, sha256=digest(cut)))
        chosen = study.execution.anchor(study.rules.select(rows), inputs[3])
        frozen = dict(base, study=VERSION, holding=source['holding'], reference_input=reference,
                      arm=arm, entry=['60m'], parent_input=source['input_sha256'], study_protocol=protocol(),
                      filters=digest(rows), prefixes=prefixes, interest=interest, add=source['add'],
                      receipt_policy=source['receipt_policy'])
        if arm == 'discretion':
            frozen.update(price=source['price'], vwap=source['vwap'])
        frozen['input_sha256'] = digest(frozen)
        yield frozen, rows, chosen


def snapshot(frozen, events, chosen, arm, ticks):
    check(frozen['arm'] == arm in ARMS and ticks in (1, 2) and frozen['filters'] == digest(events)
          and frozen['study'] == VERSION and frozen['study_protocol'] == protocol() and frozen['entry'] == ['60m']
          and all(v['frequency'] == '60m' for v in chosen.values())
          and all(e['frequency'] == '60m' or e['action'] != 'OPEN' and e['reason'] != 'PASS' for e in events)
          and frozen['input_sha256'] == digest({k: v for k, v in frozen.items() if k != 'input_sha256'}),
          'HOUR_INPUT')
    return dict(study.old.snapshot(frozen, 'daily', ticks, chosen), decision_policy=VERSION + '_' + arm,
                position_policy='conditional_one_lot_and_rebreak_v1')


def execute(window, product, inputs, labels, loader):
    from app.backtest_center.native_plus import run_engine
    from scripts.research.subing_dynamic_audit import audit
    from scripts.research.subing_dynamic_report import read
    folder = ROOT / window / product
    check(folder.resolve() == folder and product in study.PRODUCTS and window in study.WINDOWS, 'DIRECTORY')
    folder.mkdir(parents=True, exist_ok=True)
    identity = pins(), protocol(), study.old.audit_pins()
    ctx = study.old.context(window, product, inputs)
    runs = []
    for frozen, rows, chosen in prepare(window, product, inputs, loader, ctx):
        for tick in (1, 2):
            check(identity == (pins(), protocol(), study.old.audit_pins()), 'SOURCE_DRIFT')
            with localcontext(Context(prec=28)):
                snap = snapshot(frozen, rows, chosen, frozen['arm'], tick)
                uid = digest(snap)
                path = folder / (uid + '.json')
                check(path.resolve() == path, 'EVIDENCE_PATH')
                if not path.exists():
                    run = study.build(inputs, ctx[-1], snap, rows, chosen)
                    check(run.snapshot == snap, 'RUN_SNAPSHOT')
                    print('START', window, product, frozen['arm'], tick, uid[:12], flush=True)
                    result = run_engine(run)
                    study.old.original.seal(path, dict(run_id=uid, snapshot=snap, result=result,
                                                       result_sha256=digest(result)))
                    del run, result
                record = json.loads(path.read_bytes())
                result = record['result']
                body = result['report']
                check(record['snapshot'] == snap and body['filters'] == rows
                      and D(body['evaluation_initial_equity']) == D('1000000')
                      and body['evaluation_initial_position'] == 'FLAT'
                      and study.AT(body['evaluation_start_at']) == study.AT(inputs[2][0]['first_session_open'])
                      and body['input_minute_count'] == sum(len(p.minutes) for _, p, _ in inputs[0])
                      and result['summary']['physical_contracts'] == list(inputs[-1])
                      and digest(body['dated_cost_profiles']) == digest({c.contract: t.snapshot() for c, _, t in inputs[0]})
                      and all(body[k] == snap[k] for k in ('decision_policy', 'availability_policy', 'money_policy'))
                      and [{k: v for k, v in a.items() if k != 'status'} for a in body['applications']]
                      == list(chosen.values()), 'HOUR_READBACK')
                stats = audit(result, inputs[0], inputs[2], tick)
                check(all(r['frequency'] == '60m' for r in stats['rounds']), 'HOUR_RECEIPTS')
                item = dict(run_id=uid, result_sha256=record['result_sha256'])
                proof = dict(item, audit_pins=identity[2], **stats)
                item['audit_sha256'] = digest(proof)
                study.old.original.seal(folder / (uid + '-' + digest(proof) + '.audit'), proof)
                read(folder, item)
                runs.append(item)
                print('VERIFIED', window, product, frozen['arm'], tick, flush=True)
                del record, result, body
            gc.collect()
    check(len(runs) == len(ARMS) * 2 and identity == (pins(), protocol(), study.old.audit_pins()), 'SOURCE_DRIFT')
    proof = dict(window=window, product=product, runs=runs, pins=identity[0], study_protocol=identity[1], audit=identity[2])
    study.old.original.seal(folder / ('verified-' + digest(proof) + '.json'), proof)
    print('GROUP', window, product, len(runs), flush=True)


if __name__ == '__main__':
    study.old.original.main(execute, __file__)
