"""Post-result exploration: keep only timed admissions that 04 classified as near."""
from copy import copy
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_cost46 as costs
from scripts.research import subing_adaptive_evaluation as evaluation
from scripts.research import subing_adaptive_learning41 as learning
from scripts.research.subing_adaptive_study45 import attribution


ROOT = learning.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-45/intersection'
PLAN = 'dfd943d2d84a8753345646b11f34651b1ec6a76634fa7550a78bccd30af40329'
COST = 'f9edcd018a7f0a45e5e7cd34891e63c752c99d5d5fa9083d40d7fb05bb8356e6'
POLICY = 'subing_adaptive45_timed_admission_intersection_relative04_near_v1'
D = Decimal


def _require(condition, code):
    if not condition:
        raise ValueError(f'INTERSECTION45_{code}')


def _check_plan():
    raw = (ROOT / 'docs/research/subing-adaptive-intersection45.md').read_bytes()
    protocol, separator, _ = raw.partition('\n## 结果\n'.encode())
    _require(separator and sha256(protocol).hexdigest() == PLAN, 'PROTOCOL')


def screen(row):
    actual = row['action']
    side = row['side']
    _require(side in ('LONG', 'SHORT') and (not actual.startswith('OPEN_') or actual == f'OPEN_{side}'), 'SIDE')
    if actual != f'OPEN_{side}':
        return actual
    _require(row['geometry'] in {'NEAR', 'FAR', 'UNPROVEN'}, 'GEOMETRY_IDENTITY')
    if row['geometry'] != 'NEAR':
        return 'WAIT_EVIDENCE'
    at = datetime.fromisoformat(row['at'])
    _require(all(datetime.fromisoformat(row['history'][horizon]['known_through']) < at and
                 row['history'][horizon]['scales'][key]['verdict'] == 'NEAR'
                 for horizon in ('20', '60') for key in ('price', 'atr20')), 'NEAR_FEATURE_PREFIX')
    return actual


def actions(rows, column):
    revisions = learning._actions(rows, column)
    return tuple(dict(row, at=datetime.fromisoformat(row['at']),
                      last_reference=datetime.fromisoformat(row['last_reference'])) for row in revisions)


def _natives(prepared, gate, market, profile, frozen):
    factor, ticks = costs.PROFILES[profile]
    original = gate.data[0]
    _require(prepared[2] == original and costs._input_identity(original) == frozen['original_minute_sha256'],
             'ORIGINAL_MARKET_DIGEST')
    derived = costs._costed_tape(original, factor)
    _require(costs._input_identity(derived) == frozen['derived_minute_sha256'] and
             costs._profile_identity(factor, ticks) == frozen['profile_id'] and
             D(market['tick']) == D(frozen['native_tick']), 'COST_MARKET_DIGEST')
    data = (derived, *gate.data[1:])
    active = prepared[:2] + (derived,) + prepared[3:]
    active_gate = copy(gate)
    active_gate.data = data
    active_gate.work = copy(gate.work)
    active_gate.work._load_market(data)
    audit_market, witness = costs._verification_market(market, data, factor, ticks)
    return active, active_gate, data, audit_market, witness


def _entries(run, metrics):
    """Attribute all actual openings, including a final open trade if one remains."""
    candidates = {row['request_id']: row for row in run['candidates'] if row.get('request_id')}
    closed = {row['round_id']: row for row in run['rounds']}
    paths = {}
    open_key = None
    for fill in run['fills']:
        if fill['action'] != 'OPEN':
            continue
        request = fill['decision_id']
        row = candidates[request]
        _require(fill['side'] == row['side'] and fill['contract'] == 'JM2605', 'FILLED_SIGNAL_IDENTITY')
        key = (fill['contract'], row['source'], row['at'], row['side'])
        _require(key not in paths, 'DUPLICATE_FILL_PATH')
        round_ = closed.pop(request, None)
        if round_ is None:
            _require(open_key is None and metrics['terminal_quantity'] > 0, 'OPEN_TERMINAL_IDENTITY')
            open_key = key
            paths[key] = D(0)
        else:
            paths[key] = D(round_['gross']) - D(round_['fees'])
    _require(not closed and len(paths) == metrics['entries'] and
             bool(open_key) == bool(metrics['terminal_quantity']), 'FILLED_SIGNAL_COVERAGE')
    if open_key:
        paths[open_key] = D(metrics['net']) - sum(paths.values(), D(0))
    _require(sum(paths.values(), D(0)) == D(metrics['net']), 'FILL_MARK_RECONCILIATION')
    return paths, open_key


def _comparison(control, alternative):
    left = evaluation.evaluate(control['run'], control['proof'])
    right = alternative['metrics']
    _require(payload_hash(left) == payload_hash(control['metrics']), 'CONTROL_AUDIT_DIGEST')
    pair = evaluation.paired(left, right)
    before, before_open = _entries(control['run'], left)
    after, after_open = _entries(alternative['run'], right)
    impact = attribution(before, after)
    _require(impact['total'] == pair['net_change'], 'ATTRIBUTION_PARITY')
    allowed = {(row['at'], row['side']) for row in control['run']['candidates']
               if row['action'] == 'OPEN_' + row['side']}
    changes = []
    for key in sorted(before.keys() | after.keys(), key=lambda key: (datetime.fromisoformat(key[2]), key[3])):
        contract, source, at, side = key
        _require((at, side) in allowed, 'ADDED_MARKET_ADMISSION')
        changes.append(dict(contract=contract, source=source, at=at, side=side,
                            outcome='SHARED' if key in before and key in after else 'RELEASED' if key in after
                            else 'REMOVED', before=before.get(key), after=after.get(key),
                            before_mark_basis='TERMINAL_MARK' if key == before_open else None,
                            after_mark_basis='TERMINAL_MARK' if key == after_open else None))
    return dict(pair=pair, path_impact=impact, openings=changes,
                without_winner={label: metric['closed']['without_winners']['total']
                                for label, metric in [('timed', left), ('intersection', right)]})


def _window(batch, old, profiles):
    prepared, gate, market, *_ = learning._window(batch)
    rows = [dict(row, intersection=screen(row)) for row in old['decisions']]
    original, revised = actions(rows, 'action'), actions(rows, 'intersection')
    base_count = sum(row['action'].startswith('OPEN_') for row in original)
    retained = sum(row['action'].startswith('OPEN_') for row in revised)
    signal_sha = payload_hash([dict(row, geometry=source['geometry']) for row, source in zip(revised, rows, strict=True)])
    scenarios = {}
    for profile, (factor, ticks) in costs.PROFILES.items():
        frozen = profiles[profile]
        control = frozen['policies']['timed']
        _require(payload_hash(original) == control['run']['action_sha256'], 'CONTROL_SIGNAL_TAPE')
        active, active_gate, data, audit_market, witness = _natives(prepared, gate, market, profile, frozen)
        policy_reference = dict(control['run'], input_signal_sha256=signal_sha, action_sha256=payload_hash(revised),
                                source_policies=dict(control['run']['source_policies'], entry=POLICY))
        run = costs._run(active, active_gate, data, revised, policy_reference, 'intersection45', profile, factor, ticks)
        proof = costs.timed.audit._reconcile(run, audit_market, *witness)
        metrics = evaluation.evaluate(run, proof)
        offset = D(market['tick'])*ticks
        alternative = dict(run=run, proof=proof, metrics=metrics,
                           p6=costs._plans(run, audit_market, D(market['tick']), offset),
                           rejections=costs._rejections(run, proof, market, offset))
        comparison = _comparison(control, alternative)
        scenarios[profile] = dict(candidate=alternative, comparison=comparison,
                                  reference_sha256=payload_hash(control['run']), reference_metrics=control['metrics'],
                                  original_input_sha256=frozen['original_minute_sha256'],
                                  derived_input_sha256=frozen['derived_minute_sha256'])
    return dict(crosses=len(rows), timed_admissions=base_count, retained_admissions=retained,
                input_signal_sha256=signal_sha, profiles=scenarios,
                decisions=[dict(at=row['at'], side=row['side'], geometry=row['geometry'],
                                timed=row['action'], action=row['intersection'], known_at=row['known_at']) for row in rows])


def report():
    _check_plan()
    costs._check_plan()
    load = costs.evidence._checked
    historical = load(ROOT, f'output/subing-adaptive-41/learning/{costs.LEARNING}.json', costs.LEARNING)
    recorded = load(ROOT, f'output/subing-adaptive-46/cost/{COST}.json', COST)
    _require(historical['plan'] == learning.PLAN and recorded['plan'] == costs.PLAN and
             recorded['learning_sha256'] == costs.LEARNING, 'FROZEN_ARCHIVE_SCOPE')
    windows = {str(batch): _window(batch, historical['windows'][str(batch)], recorded['windows'][str(batch)])
               for batch in (36, 37, 40)}
    return _wire(dict(plan=PLAN, entry_policy=POLICY, cost_sha256=COST, learning_sha256=costs.LEARNING,
                      scope='EXPLORATORY_KNOWN_OUTCOMES', independent_score=None, windows=windows))


def store(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':')).encode()
    path = OUTPUT / (sha256(raw).hexdigest() + '.json')
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        with path.open('xb') as handle:
            handle.write(raw)
    _require(path.read_bytes() == raw, 'OUTPUT_DIGEST')
    return path


if __name__ == '__main__':
    value = report()
    print(store(value))
    for batch, window in value['windows'].items():
        print(batch, window['timed_admissions'], window['retained_admissions'])
        for profile, item in window['profiles'].items():
            print(profile, item['candidate']['metrics']['net'], item['comparison']['path_impact'],
                  item['comparison']['without_winner'])
