"""Read the post-hoc accounts. Each restricted decision tape has a complete mixed-period parent."""
from collections import defaultdict
from decimal import localcontext
import gc
import json

from app.backtest_center.codec import digest
from scripts.research import subing_entrylab_report as report, subing_entrylab_sensitivity as lab
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, TICKS, study

old, audit = report.old, report.audit
BASES = ('impulse', 'force', 'hour_rules')
PAIR = dict(wide=('impulse',), hour=('hour_rules', 'force'), trail=('hour_rules', 'hour'))


def runset(spec, w, p):
    folder = spec.ROOT / w / p
    if spec is lab.hour:
        fields = dict(pins=spec.pins(), study_protocol=spec.protocol(), audit=study.old.audit_pins())
    else:
        fields = spec.identity()
    _, proof = audit.unique_proof(folder, window=w, product=p, **fields)
    check(len(proof['runs']) == len(TICKS) * len(spec.ARMS), 'SENSITIVITY_COUNT')
    return {k: item for k, item in zip(((arm, tick) for arm in spec.ARMS for tick in TICKS), proof['runs'], strict=True)}


def decisions(events, arm):
    check(arm in lab.ARMS, 'SENSITIVITY_ARM')
    return events if arm == 'wide' else lab.hour.restrict(events)


def cohort(w, p, manifest, prior, initial, proofs, registry):
    root = old.direction.forward.OUTPUT if w == 'forward' else old.direction.market.directory(p)
    bars, crosses = audit.facts(p, root, manifest)
    records, meta, tape, signatures = {}, {}, {}, {}
    for arm in (*BASES, *lab.ARMS):
        spec = lab.hour if arm == 'hour_rules' else lab.first if arm in BASES else lab
        label = 'rules' if arm == 'hour_rules' else arm
        for tick in TICKS:
            item = proofs[spec][label, tick]
            record, stats = audit.read(spec.ROOT / w / p, item)
            snap, body = record['snapshot'], record['result']['report']
            events = body['filters']
            report.consistent(registry, snap)
            if arm == 'impulse' and tick == 1:
                anchor, days = snap, stats['days']
            check(snap['arm'] == label and snap['ticks'] == tick and snap['window'] == w and snap['product'] == p
                  and snap['rank'] == manifest['rank'] and snap['factors'] == manifest['pins']
                  and all(snap[k] == anchor[k] for k in (*old.FIELDS, 'reference_input', 'interest', 'parent_input'))
                  and stats['audit_pins'] == study.old.audit_pins() and stats['fills'] == len(body['native_fills'])
                  and stats['days'] == days, 'SENSITIVITY_GROUP')
            audit.validate_cuts(snap['prefixes'], events, anchor['prefixes'])
            signatures[arm, tick] = snap['input_sha256'], snap['filters'], snap['selected']
            if tick == 2:
                check(signatures[arm, 1] == signatures[arm, 2], 'COST_PAIR')
            if arm in BASES:
                control = prior if spec is lab.hour else initial
                expected = control['tables'][w][str(tick)][arm]['accounts'][p]
                check(expected == (old.summarize(stats) if spec is lab.hour else audit.account(stats)),
                      'CONTROL_RECEIPT')
                if tick == 1:
                    tape[arm] = events
            else:
                chosen = {AT(a['at']): {k: v for k, v in a.items() if k != 'status'} for a in body['applications']}
                frozen = {k: v for k, v in snap.items() if k not in old.META - {'input_sha256'}}
                check(snap == lab.snapshot(frozen, events, chosen, arm, tick)
                      and events == decisions(tape['impulse' if arm == 'wide' else 'force'], arm)
                      and all(r['frequency'] in snap['entry'] for r in stats['rounds']), 'SENSITIVITY_TAPE')
                if arm in ('wide', 'trail'):
                    check(signatures[arm, tick][1:] == signatures[PAIR[arm][-1], tick][1:], 'SAME_ENTRY')
                info = old.check_receipts(record, stats, bars, crosses)
                info['locked'] = lab.holding.verify(body, bars, 'rules' if arm == 'hour' else 'trail')
                info['residuals'] = audit.verify_residual(body, 'add')
                meta[arm, tick] = info
            records[arm, tick] = stats
    return records, meta


def cell(data, details, tick):
    table = {}
    for a in (*BASES, *lab.ARMS):
        records = data[a, tick]
        check(set(records) == set(study.PRODUCTS), 'SENSITIVITY_UNIVERSE')
        total, accounts = report.summarize(records, study.PRODUCTS)
        row = table[a] = dict(total=total, accounts=accounts, by=report.distribution(records))
        if a in lab.ARMS:
            row['checks'] = details[a, tick]
            row['locked'] = sum(x['locked'] for x in row['checks'].values())
            row['compare'] = {b: dict(report.compare(total, table[b]['total']),
                                      rounds=report.paired(records, data[b, tick])) for b in PAIR[a]}
    return table


def collect():
    initial = json.loads((lab.first.ROOT / ('report-' + lab.PARENT + '.json')).read_bytes())
    check(digest(initial) == lab.PARENT and lab.first.identity() == initial['development'], 'PARENT_REPORT')
    prior = audit.prior_study()
    manifests = dict(universe=old.direction.market.evidence()[1], forward=old.direction.forward.manifests(study.PRODUCTS))
    check(digest(manifests['forward']) == old.direction.forward.FACTORS_PIN, 'FORWARD')
    groups = {(w, p): {s: runset(s, w, p) for s in (lab.first, lab.hour, lab)}
              for w in lab.WINDOWS for p in study.PRODUCTS}
    tables, registry, ids = {}, {}, set()
    for w in lab.WINDOWS:
        data, checks = defaultdict(dict), defaultdict(dict)
        for p in study.PRODUCTS:
            records, meta = cohort(w, p, manifests[w][p], prior, initial, groups[w, p], registry)
            for key, record in records.items():
                check(record['run_id'] not in ids, 'REUSED_ACCOUNT')
                ids.add(record['run_id'])
                data[key][p] = record
            for key, item in meta.items():
                checks[key][p] = item
            gc.collect()
            print('RECONCILED', w, p, flush=True)
        tables[w] = {str(t): cell(data, checks, t) for t in TICKS}
    check(len(ids) == len(groups)*len(TICKS)*(len(BASES)+len(lab.ARMS)), 'SENSITIVITY_DENOMINATOR')
    return dict(identity=lab.identity(), tables=tables, count=len(ids), new=len(groups)*len(TICKS)*len(lab.ARMS),
                common=registry, audit=lab.engine.pins([__file__, report.__file__, audit.__file__, old.__file__]))


if __name__ == '__main__':
    with localcontext() as ctx:
        ctx.prec = 28
        data = collect()
        path = lab.ROOT / ('summary-' + digest(data) + '.json')
        study.old.original.seal(path, data)
        print('SEALED', data['new'], data['count'], path.name, flush=True)
