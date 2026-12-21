"""Compare known real-volume answers against the fixed 51 action gate stack."""
from collections import Counter, defaultdict
from decimal import Decimal
from hashlib import sha256

from app.market_data.research_inputs import _wire
from scripts.research import subing_adaptive_geometry48 as archive
from scripts.research import subing_adaptive_opening53 as accounts
from scripts.research import subing_adaptive_training51 as training
from scripts.research import subing_adaptive_transfer52 as transfer
from scripts.research import subing_adaptive_view53 as view

W = accounts.w
PLAN = '6bd888546f868c6e06051a11b5687553233dd778c0f786ac0a0980e85602a4e2'
POLICY = 'subing_adaptive54_development_answered_actual_action_v1'
OUTPUT = W.OUTPUT.parent / 'subing-adaptive-54/actions'
ARMS = ('half', 'cross_month_A', 'screen28')
MARCH = ('jm', 'JM2605', '15m', '2026-03-02', '2026-03-02T03:30:00+00:00', 'LONG')


def check(ok, key):
    if not ok:
        raise ValueError('ACTIONS54_' + key)


def protocol():
    raw = (archive.ROOT / 'docs/research/subing-adaptive-actions54.md').read_bytes()
    body, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(body).hexdigest() == PLAN, 'PROTOCOL')
    transfer.check_plan()
    view.check_plan()
    return accounts.protocol()


def action_class(action):
    if action is None:
        return None
    if action in ('OPEN_LONG', 'OPEN_SHORT'):
        return 'OPEN'
    if action in ('OBSERVE', 'WAIT_EVIDENCE', 'WAIT_OPENING_RANGE', 'WAIT_COMMON_HISTORY'):
        return 'WAIT'
    if action == 'DO_NOT_OPEN':
        return 'ABANDON'
    return None


def _old_key(row, side):
    return transfer._key(row['product'], row['contract'], row['frequency'], row['trading_day'],
                         row.get('bar_end', row.get('at')), side)


def original_answers(eligible):
    values = defaultdict(list)

    def add(row, side, action, name, batch):
        if action is None:
            return
        key = _old_key(row, side)
        if key in eligible:
            values[key].append(dict(action=action, case=name, batch=batch, volume=row.get('volume'),
                                    volume_ratio=row.get('volume_ratio')))

    data27, data36, data37, data39 = (archive._read(*archive.SOURCES[i]) for i in (27, 36, 37, 39))
    for name, row in data27['shorts']['charts'].items():
        add(row['facts'], 'SHORT', row['owner_actual'], name, 27)
    for name, row in data37['cases'].items():
        add(row['market'], row['group'].split(':')[-2], row['actions']['actual']['original_action'], name, 37)
    for name, row in data37['transfer']['cases'].items():
        add(row['market'], 'SHORT', row['original_actual'], name, 37)
    for name, row in data39['items'].items():
        add(row, 'SHORT', row['answers']['actual']['human'], name, 39)
    added = data37['cases']['MAR02']
    check(_old_key(added['market'], 'LONG') == MARCH and
          added['actions']['actual']['original_action'] == 'OPEN_LONG' and
          Decimal(added['market']['volume']) == 54934, 'MARCH_PUBLIC_ANSWER')
    check(data36['a23'] == data37['a23'], 'A23_REASSERTION')
    return values


def make_human(rows):
    raw = set(row['action'] for row in rows)
    status = 'UNAVAILABLE' if not raw else 'AGREED' if len(raw) == 1 else 'CONFLICT'
    original = next(iter(raw)) if status == 'AGREED' else None
    return dict(status=status, original=original, revised=original, actual_revision=None, originals=rows)


def screen_technical(ref, cross, geometry):
    check(geometry['target_source'] == ref['source'] == cross['source'] and
          geometry['known_at'] == ref['confirmed_at'] and geometry['direction'] == ref['side'] and
          geometry['width'] == view.PRIMARY, 'SCREEN_BINDING')
    if ref['reason'] != cross['half_median']['reason']:
        return dict(ref, geometry=geometry['verdict'])
    check(ref['aligned'], 'SCREEN_LOCAL_GATE')
    before = {'NEAR': 'OPEN_' + ref['side'], 'FAR': 'DO_NOT_OPEN', 'UNPROVEN': 'WAIT_EVIDENCE'}[geometry['verdict']]
    discipline = W.base.entry.opening.RangeDecision(ref['range_reason'])
    action = W.base.entry.opening.qualify_entry(before, discipline)
    return dict(ref, geometry=geometry['verdict'], action=action, before_range=before, reason=geometry['reason'])


def project(action, ref, cross, geometry_reason, human_geometry):
    reason = action['reason']
    if ref['reason'] != cross['half_median']['reason']:
        if reason.startswith(('LOCAL_', 'A24_FLAT_SHORT')):
            first = 'LOCAL_SLOPE'
        elif reason.startswith(('A16_', 'A25_', 'CONFLICTING_PRIOR_')):
            first = 'UPPER_TIMEFRAME'
        else:
            first = 'OTHER_ENTRY_GATE'
    elif action['before_range'].startswith('OPEN_'):
        first = 'OPENING_RANGE' if action['action'] == 'WAIT_OPENING_RANGE' else 'ALL_TECHNICAL_GATES_PASS'
    else:
        check(reason == geometry_reason, 'GEOMETRY_REASON')
        first = 'GEOMETRY_UNPROVEN' if action['geometry'] == 'UNPROVEN' else 'GEOMETRY_FAR'
    return dict(action=action['action'], action_class=action_class(action['action']), before_range=action['before_range'],
                verdict=action['geometry'], geometry_reason=geometry_reason,
                geometry_matches_human=(None if action['geometry'] == 'UNPROVEN' else action['geometry'] == human_geometry),
                first=first, reason=reason, range_reason=action['range_reason'])


def _account_rows(results, n):
    return {(arm, cost): accounts.base_account(n, arm, cost, results)
            for arm in W.ARMS for cost in W.f.PROFILES}


def _read_account(history, key, expected):
    digest, body = history
    product, contract, freq, day, at, side = key
    rows = [r for r in body['signal_decisions'] if (r['product'], r['contract'], r['frequency'],
                                                   r['at'], r['side']) == (product, contract, freq, at, side)]
    check(len(rows) == 1 and rows[0] == _wire(expected), 'SEALED_TECHNICAL_ACTION')
    decision, = rows
    attempts = [r for r in body['attempts'] if r['at'] == at]
    check(len(attempts) <= 1, 'ATTEMPT_DUPLICATE')
    if not attempts:
        return dict(receipt=digest, action=decision['action'], attempt=None, order_events=[], fill=None)
    attempt, = attempts
    check((attempt['contract'], attempt['known_at'], attempt['side']) ==
          (contract, decision['confirmed_at'], side) and decision['action'] == 'OPEN_' + side, 'ATTEMPT_BINDING')
    request = attempt.get('request_id')
    events = [r for r in body['order_events'] if request and r['decision_id'] == request]
    fill_rows = [r for r in body['fills'] if r['action'] == 'OPEN' and request and r['decision_id'] == request]
    check(len(fill_rows) <= 1, 'FILL_DUPLICATE')
    fill = fill_rows[0] if fill_rows else None
    check(not request or (events and events[0]['status'] == 'PENDING' and
                         events[0]['at'] == attempt['known_at'] and
                         all(r['contract'] == contract for r in events) and
                         all(W.f.clock(a['at']) < W.f.clock(b['at']) for a, b in zip(events, events[1:])) and
                         (events[-1]['status'] == 'FILLED') == bool(fill)), 'ORDER_EVENT_BINDING')
    if fill:
        check((fill['contract'], fill['trading_day'], fill['side']) == (contract, day, side) and
              W.f.clock(fill['fill_at']) > W.f.clock(attempt['known_at']) and
              events[-1]['at'] == fill['fill_at'], 'FILL_BINDING')
    return dict(receipt=digest, action=decision['action'], attempt=attempt, order_events=events, fill=fill)


def _one(source, cross, tape, scales, bank):
    key = tuple(source['key'])
    observed, ref = W.base.entry.AT(cross['confirmed_at']), tape.judge(cross)
    feature = source['feature']
    if (feature['status'] != 'VERIFIED' or feature['source'] != cross['source'] or
            abs(Decimal(feature['height']) - Decimal(cross['height'])) > transfer.RESOLUTION):
        return dict(status='ANSWERED_PHYSICAL_SOURCE_UNPROVEN')
    scale = scales[key[1], key[2], transfer._at(key[4])]
    altered = W.f.apply_rules(ref, cross, scale=scale)
    supported = W.common.eligible(ref, scale, policy=training.POLICY)
    sealed_ref = ref
    if not supported and ref['action'].startswith('OPEN_'):
        sealed_ref = dict(ref, action='WAIT_COMMON_HISTORY',
                          evidence=W.payload_hash((W.VERSION, ref['evidence'], scale['source'])))
    item = view.evaluate_view(tape.rows['15m'], target_at=ref['at'], as_of=observed,
                              expected_height=cross['height'], direction=ref['side'])
    projected_screen = screen_technical(ref, cross, item)
    technical = {arm: project(row, ref, cross, reason, source['human']) for arm, row, reason in (
        ('half', ref, cross['half_median']['reason']), ('cross_month_A', altered, scale['reason']),
        ('screen28', projected_screen, item['reason']))}
    account = {arm: {cost: _read_account(bank[arm,cost], key, row) for cost in W.f.PROFILES}
               for arm, row in (('ref', sealed_ref), ('A', altered))}
    return dict(status='BOUND', target_source=cross['source'], known_at=observed, close=cross['close'],
                volume=cross['volume'], volume_ratio=cross['volume_ratio'], ema_slope=cross['ema_slope'],
                strictly_prior_higher=ref['higher'], technical=technical, common_support=supported, account=account,
                screens={k: v for k, v in item.items() if k != 'sensitivity'}, cross_month=scale,
                half=cross['half_median'])


def study(output=OUTPUT):
    history = protocol()
    original = archive._read(f'output/subing-adaptive-52/transfer/{view.BASE}.json', view.BASE)
    sources = {tuple(item['key']): item for item in original['cases']}
    check(len(sources) == len(original['cases']) == 54 and MARCH in sources, 'COHORT')
    human = original_answers(sources)
    cases = {key: dict(key=key, case_ids=sorted({x['case'] for x in item['originals']}),
                      human_geometry=item['human'], human=make_human(human[key])) for key, item in sources.items()}
    coverage, bound = {}, set()
    for n, sha in W.FOLDS.items():
        fold = W.tapes.load_fold(n)
        check(sha256(W.tapes.universe._bytes(fold)).hexdigest() == sha and
              fold['test_through'] <= transfer.SCOPE_END, 'FOLD')
        valid = {key for key in sources if key[0] == 'jm' and key[2] == '15m' and key[3] in fold['test_days']}
        coverage[n] = dict(fold_sha=sha, since=fold['test_since'], through=fold['test_through'],
                           eligible=len(valid), matched=0)
        for key in valid:
            check('fold' not in cases[key], 'DUPLICATE_FOLD')
            cases[key].update(fold=n, status='NO_MATCHING_PHYSICAL_TEST_CROSS')
        if not valid:
            continue
        scales, bank = training.verdicts(n), _account_rows(history, n)
        for segment in W.tapes.iter_fold_segments(n):
            if segment['physical_contract'] not in {key[1] for key in valid}:
                continue
            observed = {transfer._key(c['product'], c['physical_contract'], c['frequency'],
                         c['trading_day'], c['bar_end'], c['direction']): c for c in segment['crossings']['15m']}
            targets = valid & observed.keys()
            if not targets:
                continue
            tape = W.base.entry.Tape(W.Physical(segment).item)
            for key in sorted(targets):
                check(key not in bound, 'DUPLICATE_CROSS')
                bound.add(key)
                cases[key].update(_one(sources[key], observed[key], tape, scales, bank))
                coverage[n]['matched'] += int(cases[key]['status'] == 'BOUND')
    scores = {name: {arm: Counter() for arm in ARMS} for name in ('original','revised')}
    for key, case in sorted(cases.items()):
        case.setdefault('status', 'OUTSIDE_JM15_TEST_FOLDS')
        if case['status'] != 'BOUND':
            continue
        check(all((answer['volume'] is not None and Decimal(answer['volume']) == Decimal(case['volume']))
                  or (answer['volume'] is None and answer['volume_ratio'] == case['volume_ratio'])
                  for answer in case['human']['originals']), 'ACTUAL_VOLUME_BINDING')
        labels = {}
        for name, by_arm in scores.items():
            actual = action_class(case['human'][name])
            labels[name] = {}
            for arm, entry in case['technical'].items():
                graded = ('NO_ACTION_LABEL' if actual is None else
                          'MATCH' if entry['action_class'] == actual else 'DISAGREE')
                labels[name][arm] = graded
                by_arm[arm][graded] += 1
        case['scores'] = labels
    check(cases[MARCH]['status'] == 'BOUND', 'MARCH_RECEIPT')
    volume = archive._read(*view.VOLUME_SOURCE)
    a4 = volume['cases']['A4']
    excluded_revision = dict(case='A4', actual_volume=a4['market']['volume'], hypothetical_volume=47713,
                             original=a4['evaluations']['47713']['original_action'],
                             revised='OPEN_LONG', reason='A23_HYPOTHETICAL_VOLUME_ONLY',
                             source=volume['a23_source_sha256'])
    body = dict(protocol=PLAN, policy=POLICY, source_51=accounts.reference.MATRIX,
                source_52=view.BASE, model_53=view.POLICY, independent_score=None,
                covered=coverage, statuses=Counter(case['status'] for case in cases.values()),
                scores=scores, cases=list(cases.values()), excluded_revision=excluded_revision)
    return W.base.entry.store(output, body)


if __name__ == '__main__':
    print(study())
