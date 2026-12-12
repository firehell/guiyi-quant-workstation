"""Reconcile C01 against three explicitly separate offline position histories.

Only the frozen model creates entries in the baseline. S2/S3 are interventions in
private in-memory copies, never labels on the market or changes to the strategy.
"""
from __future__ import annotations

from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import json

from scripts.research import subing_original_clock_check as clock
from scripts.research import subing_original_chain_check as archive
from scripts.research import subing_original_review02_answers as review

c = clock.c
ROOT = archive.ROOT
CASE = ROOT / 'output/subing-phase1-20261021/jm-chart-01'
OUTPUT = ROOT / 'output/subing-original-discipline-10/episodes/report.json'
DAY = date(2026, 2, 4)
BJ = timezone(timedelta(hours=8))
SOURCES = {
    'owner-response-01.json': '57aabee7017cb438b307202a4e8a1bb71c06690d4dfbf050cbaf822cd4e48a57',
    'owner-response-03.json': '9a7a53735acd59a8683e3de9756857775b3bb8dfcf51126ebedde1d0d100a58a',
    'owner-response-04.json': 'fd6f674eae0a275453933ce6556abb116296fd5a84c136414b26717da39d8951',
    'owner-response-05.json': '1a69292ab1b7467fa7e22ec29aec58f9b35ee5969fa881c491838ba225d7b5cb',
    'owner-response-13.json': '71b75593548176ed5c155b331ed800d7c4a30f2e5a6a3439d7f9e090701089c3',
    'owner-response-15.json': '460c8d3dffd6a235c5ef69da437d0921b486304ae73f192456a2e66b275226b2',
    'owner-response-24.json': '4c3ec82e793399875e2c9042b584c266330ad84243d86d0cc97f76afbe590d30',
    'owner-response-25.json': '0f2d5774e33bb8cd546196c5a04a2ca8ae0f48a93831b9b909e65de86c551026',
    'support-checkpoints.json': 'c34769961fce8dca03c51821d7f2e6c56dcf24f8749bcfe443e0067d3887afee',
    'lifecycle/indicator_rows.json': '2a4ebc7c6b0bf8465b04a6bda3fe96d2bd29718a8c8e8344b59a078c80f33d60',
}
BOOK = '6e4d58dadde8a77bcb5fcd46df44167c9b58c26ccb9f9231a209d50311a6902e'
DT = datetime.fromisoformat
D = Decimal
B10_LOCK = '2065e25e3f97238df211a2874f79990e5fcff63056355197b9aedb711b94ffc6'
B10_GIVEN = DT('2025-12-18T11:30:00+08:00')


def at(value):
    return DT(f'2026-02-04T{value}:00+08:00')


def historical_inputs():
    model, rows, _, _, hashes, records, proofs = clock.data('training')
    data = {k: json.loads(archive.read(CASE / k, v)) for k, v in SOURCES.items()}
    reviewed = json.loads(archive.read(ROOT / 'output/subing-original-casebook/v2/casebook.json', BOOK))
    evidence = reviewed['cases']['oct-2026/C01']['human']
    if (data['owner-response-03.json']['possible_checkpoints'] != ['S2', 'S3']
            or not data['owner-response-03.json']['preference_not_mandatory']
            or not data['owner-response-05.json']['wait_for_completed_bar']
            or data['support-checkpoints.json']['indicator_rows_sha256'] != SOURCES['lifecycle/indicator_rows.json']
            or not data['support-checkpoints.json']['future_visible_in_prior_round']):
        raise ValueError('C01_RETROSPECTIVE_IDENTITY')
    source = {c.end(r): r for r in rows['15m'] if r['trading_day'] == str(DAY)}
    checkpoints = {}
    for p in data['support-checkpoints.json']['points']:
        stamp = DT(p['bar_end_china'])
        current = source[stamp]
        if (any(D(current[f]) != D(p[f]) for f in ('open', 'high', 'low', 'close', 'volume'))
                or D(str(current['ema'])) != D(str(p['ema21']))):
            raise ValueError('C01_OBSERVATION_DRIFT')
        checkpoints[p['label']] = stamp
    if checkpoints.get('S2') != at('09:45') or checkpoints.get('S3') != at('10:00'):
        raise ValueError('C01_CHECKPOINT_IDENTITY')
    settings, events = _slice(model, rows, hashes, records, proofs, DAY, DAY)
    return settings, events, checkpoints, evidence['later_13_45_first']


def _slice(model, rows, hashes, records, proofs, start, through):
    selected_rows = {freq: [r for r in seq if r['trading_day'] <= str(through)] for freq, seq in rows.items()}
    days = [p for p in proofs if str(start) <= p['day'] <= str(through)]
    raw = [v for v in records if start <= c.blind.recorded_minute(v).execution.bar.trading_day <= through]
    minutes = [c.blind.recorded_minute(v) for v in raw]
    _, _, sessions = c._scope(selected_rows, start, through, days)
    candidates, _, _ = c._decision_rows(selected_rows, start, hashes)
    c._validate_overlapping_bars(candidates, minutes, sessions)
    warm, events = clock.frames(selected_rows, start, raw, days)
    settings = dict(model=c.entry.entry_model_payload(model), warm=warm, since=str(start), through=str(through), scenario='base')
    return settings, events


def _inject(stream, label, at_close):
    # A scenario uses a separate simulation ledger and cannot modify the baseline.
    if (label not in ('S2', 'S3', 'B10') or stream.account.run_id != _run_id(label)
            or at_close != {'S2': at('09:45'), 'S3': at('10:00'), 'B10': B10_GIVEN}[label]
            or stream.last != at_close or stream.account.last_at != at_close):
        raise ValueError('C01_SCENARIO_SCOPE')
    state = stream.state
    fills = stream.account.fills
    has_prior_clear = fills and fills[-1].action == 'CLEAR' and fills[-1].fill_at < at_close
    if (state.quantity or state.pending_entry or state.exit_state or stream.account.positions
            or stream.account.pending_exits or stream.account.pending_opens
            or (bool(fills) if label == 'B10' else not has_prior_clear)):
        raise ValueError('C01_CANNOT_RESET_LIVE_EPISODE')
    previous, current = list(stream.series['15m'].bars)[-2:]
    if c.end(current) != at_close or c.golden(previous, current):
        raise ValueError('C01_CONDITIONAL_ENTRY_NOT_ISOLATED')
    hypothetical = c.EntryIntent('GIVEN-SCENARIO-ONLY-' + label, 'jm', 'JM2605', 'LONG',
                                 at_close, '15m', at_close, at_close.date())
    stream.state, result = c._open(stream.account, state, hypothetical, D(current['close']))
    if label == 'B10':
        return dict(scope='GIVEN_POSITION_SETUP_NOT_OWNER_ENTRY', status=result, submitted=at_close,
                    close=current['close'], fresh_golden_cross=False)
    return dict(scope='GIVEN_REENTRY_ONLY_NOT_A_MODEL_SIGNAL', status=result, submitted=at_close,
                close=current['close'], volume=current['volume'], previous_volume=previous['volume'],
                high_comparison=D(current['close']) > D('1185.5'), fresh_golden_cross=False)


def _run_id(label):
    if label == 'B10':
        return 'B10-GIVEN-SETUP'
    if label not in ('BASE', 'S2', 'S3'):
        raise ValueError('C01_UNKNOWN_EPISODE')
    return 'C01-TRAINING-BASE' if label == 'BASE' else 'C01-GIVEN-' + label


def replay_path(settings, events, label):
    run_id = _run_id(label)
    stream = clock.ResearchStream(dict(settings, run_id=run_id))
    cut = {'S2': at('09:45'), 'S3': at('10:00'), 'B10': B10_GIVEN}.get(label)
    history, condition = [], None
    for event in events:
        prior_count = len(stream.trace)
        stream.step(event)
        if cut is not None and stream.last == cut:
            condition = _inject(stream, label, cut)
        if '15m' not in event[-1]:
            continue
        state = stream.state
        held = state.exit_state
        last = stream.trace[-1] if len(stream.trace) > prior_count else None
        history.append(dict(at=stream.last.astimezone(BJ).isoformat(), quantity=state.quantity,
                            position_id=held.position_id if held else None,
                            active_after=held.basis_frequency if held else None,
                            first_break=held.first_break_at if held else None,
                            protected_run=state.holding_progress.qualified_run if held else None,
                            management=last))
    account = stream.account
    check = c._account_check(account, len(account.tape) // 2)
    return c._wire(dict(run=run_id, given=condition, minutes=stream.count, history=history,
                        candidates=stream.candidates, fills=[asdict(x) for x in account.fills],
                        order_events=[asdict(x) for x in account.order_events], final_quantity=stream.state.quantity,
                        account_sha256=check, pending_exits=sorted(account.pending_exits),
                        pending_opens=sorted(account.pending_opens)))


def _compare(path):
    table = {DT(r['at']): r for r in path['history']}
    first, second = table[at('13:45')], table[at('14:00')]
    same_episode = bool(first['position_id']) and first['position_id'] == second['position_id']
    compatible = (
        same_episode and first['active_after'] == second['active_after'] == '15m'
        and first['first_break'] is not None and first['first_break'] == second['first_break']
        and DT(first['first_break']) == at('13:45') and first['management'] is not None
        and 'JM_15M_FIRST_PREVIOUS_LOW' in first['management']['reasons']
    )
    return dict(consistent_with_1345_first=compatible, same_episode=same_episode,
                at_1345=first, at_1400=second, confirms_owner_entry=False)


def verify_prefixes(path, settings, events, label, cutoffs):
    for cutoff in cutoffs:
        prefix = replay_path(settings, [r for r in events if DT(r[0]) <= cutoff], label)
        for key in ('history', 'fills', 'order_events', 'candidates'):
            if path[key][:len(prefix[key])] != prefix[key]:
                raise ValueError('EPISODE_PREFIX_CHANGED')
        if not prefix['history'] or DT(prefix['history'][-1]['at']) != cutoff:
            raise ValueError('EPISODE_CUTOFF_NOT_OBSERVED')
    path['verified_through'] = [t.astimezone(BJ).isoformat() for t in cutoffs]


def rebound():
    # The B10 premise is four lots under 30m management, not an observed opening.
    # Back up exactly six 15m closes from the prior day session end to exercise
    # the handover without mutating quantity or the previous-low counter.
    lock = json.loads(archive.read(ROOT / review.DIRECTORY / '02/b/input-lock.json', B10_LOCK))
    first, second = map(DT, lock['cases']['B10']['cutoffs'])
    model, rows, _, _, hashes, records, proofs = clock.data('training')
    settings, events = _slice(model, rows, hashes, records, proofs, B10_GIVEN.date(), date(2025, 12, 19))
    events = [r for r in events if DT(r[0]) <= DT('2025-12-19T09:15:00+08:00')]
    path = replay_path(settings, events, 'B10')
    verify_prefixes(path, settings, events, 'B10', [B10_GIVEN, first, second])
    managed = [r['management'] for r in path['history'] if r['management']]
    if ([m['frequency'] for m in managed] != ['15m'] * 6 + ['30m'] * 4
            or not managed[5]['handover'] or DT(managed[6]['bar_end']) != first
            or DT(managed[9]['bar_end']) != second
            or [m['quantity'] for m in managed[6:]] != [4, 3, 3, 3]
            or [m['exit']['action'] if m['exit'] else None for m in managed[6:]] != ['REDUCE', None, None, 'CLEAR']
            or [(f['action'], f['quantity']) for f in path['fills']] != [('OPEN', 4), ('REDUCE', 1), ('CLEAR', 3)]
            or path['pending_exits'] or path['final_quantity']):
        raise ValueError('B10_REBOUND_OR_HANDOVER_CHANGED')
    return dict(lock=B10_LOCK, answers=review.ANSWERS_SHA256, case=review.approved_answers()['B10'],
                path=path, owner_entry_proven=False, independent_score=None)


def report():
    settings, events, checkpoints, statement = historical_inputs()
    paths = {label: replay_path(settings, events, label) for label in ('BASE', 'S2', 'S3')}
    _, old = clock.training_report()
    fields = ('action', 'side', 'contract', 'quantity', 'price', 'fee', 'fill_at', 'trading_day')
    archived = [f for f in old['fills'] if f['trading_day'] == str(DAY)]
    if [[r[k] for k in fields] for r in archived] != [[r[k] for k in fields] for r in paths['BASE']['fills']]:
        raise ValueError('C01_BASELINE_DIFFERS_FROM_OPENED_REPLAY')
    for label, path in paths.items():
        clock_at = checkpoints.get(label, at('09:15'))
        reference = [dict(row, simulation_only_intent_id=row['simulation_only_intent_id'].replace(
            paths['BASE']['run'], path['run'], 1)) for row in paths['BASE']['candidates']]
        if not reference or path['candidates'] != reference:
            raise ValueError('C01_ANNOTATION_IN_SIGNAL')
        verify_prefixes(path, settings, events, label, [clock_at, at('13:45'), at('14:00')])
        path['comparison'] = _compare(path)
    return dict(scope='HISTORICAL_COMPATIBILITY_ONLY_NO_OWNER_TRADE_EVIDENCE', owner_statement=statement,
                training_index=archive.INDEX, sources=SOURCES, casebook=BOOK, model=c.MODEL_SHA,
                quantity=c.blind.OPEN_LOTS, risk_probe=str(c.blind.RISK_PROBE),
                independent_score=None, verified_original_reentry=False, paths=paths, B10=rebound())


if __name__ == '__main__':
    data = report()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    raw = c.blind.encoded(data)
    if not OUTPUT.exists():
        c.blind.publish(OUTPUT, raw)
    if raw != OUTPUT.read_bytes():
        raise ValueError('C01_EXISTING_REPORT_DRIFT')
    print(c.blind.digest(raw))
