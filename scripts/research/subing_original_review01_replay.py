"""Replay the sealed 3/2 JM2605 market prefix with Review 01 rules and no supplied opening."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy
from guiyi_quant.subing_original.account import SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, apply_account_protection, apply_entry_cancellation
from guiyi_quant.subing_original_jm_research_v3 import advance_jm_research, apply_jm_research_fill
from scripts.research import subing_original_full_blind_holding as blind
from scripts.research import subing_original_jm_30m_ema_review as previous_review
from scripts.research import subing_original_jm_research_replay as old_replay
from scripts.research.subing_original_jm_entry_v5 import entry_options

CASE = old_replay.CASE
MINUTE = timedelta(minutes=1)


def _read_tape(root):
    case, frozen, identity = blind.read_opening(root, CASE)
    _, opening, public, _, thirty, receipt, _ = old_replay.read_holding(root, identity)
    directory = blind.case_directory(root, CASE)
    review = directory / 'chart-review-through-1500'
    review_model, review_sha = blind.read_json(review / 'model-lock.json')
    if (review_sha != public['model_lock_sha256'] or
            review_model['existing_1415_model_commitment'] != public['existing_1415_model_commitment']):
        raise ValueError('JM_REVIEW01_REPLAY_15M_REVIEW_LOCK')
    _, parent = blind.read_json(directory / 'open.json')
    records = list(opening['minutes'])
    hashes = {**identity, 'opening_sha256': parent, '15m_review_model_sha256': review_sha}
    contexts = public['context']
    if contexts[-7] != case['context'][-1]:
        raise ValueError('JM_REVIEW01_REPLAY_SIGNAL_PREFIX')
    for i, current in enumerate(contexts[-6:-3], start=1):
        step, step_sha = blind.read_json(directory / f'step-{i:04d}.json')
        if (step['number'] != i or step['parent_sha256'] != parent or step['model_commit'] != blind.MODEL
                or step['contexts']['15m'][-1] != current
                or datetime.fromisoformat(step['cutoff']) != datetime.fromisoformat(current['bar_end'])):
            raise ValueError('JM_REVIEW01_REPLAY_STEP_CHAIN')
        records.extend(step['minutes'])
        hashes[f'15m_step_{i}_sha256'] = step_sha
        if i < 3:
            answer, parent = blind.read_json(directory / f'answer-{i:04d}.json')
            if (answer['step_sha256'] != step_sha or answer['number'] != i
                    or datetime.fromisoformat(answer['recorded_at']) <= datetime.fromisoformat(step['locked_at'])
                    or blind.digest((directory / f'step-{i:04d}.png').read_bytes()) != answer['image_sha256']):
                raise ValueError('JM_REVIEW01_REPLAY_STEP_SEAL')
        elif step_sha != public['existing_1415_model_commitment']:
            raise ValueError('JM_REVIEW01_REPLAY_1415_STEP_MISMATCH')
    pairs = {'15m': tuple(zip(contexts[-7:-1], contexts[-6:], strict=True)), '30m': ()}
    night = []
    for i, (path, original) in enumerate(zip(('next-30m', 'next-30m-0002', 'next-30m-0003'), thirty, strict=True), 1):
        question, model, clock, question_sha, model_sha = previous_review.read_question(review / path)
        if question != original or model['opening_sha256'] != hashes['opening_sha256']:
            raise ValueError('JM_REVIEW01_REPLAY_30M_SOURCE_MISMATCH')
        records.extend(clock['checked_execution_minutes'])
        records.extend(model['remaining_checked_execution_minutes'])
        night.append(tuple(question['context'][-2:]))
        hashes[f'30m_question_{i}_sha256'] = question_sha
        hashes[f'30m_model_{i}_sha256'] = model_sha
    pairs['30m'] = tuple(night)
    records.extend(receipt['verified_minute_inputs'])
    _, hashes['closeout_receipt_sha256'] = blind.read_json(review / 'closeout/receipt.json')
    anchor = blind.recorded_minute(opening['anchor'])
    tape = tuple(map(blind.recorded_minute, records))
    if (anchor.execution.bar.bar_end != datetime.fromisoformat(case['cutoff'])
            or anchor.execution.bar.close != old_replay.opening_inputs(case)['observation'].close
            or not anchor.active_rank1 or not all(row.active_rank1 for row in tape)
            or opening['automatic_price_stop'] is not False):
        raise ValueError('JM_REVIEW01_REPLAY_ANCHOR_MISMATCH')
    _validate_coverage(tape, anchor, pairs)
    return case, frozen, anchor, tape, pairs, hashes


def _validate_coverage(tape, anchor, pairs):
    bars = tuple(row.execution.bar for row in tape)
    if (len(bars) != 181 or any(bar.physical_contract != blind.CONTRACT for bar in bars)
            or any(row.received_at < row.execution.bar.bar_end for row in tape)):
        raise ValueError('JM_REVIEW01_REPLAY_MINUTE_SCOPE')
    for a, b in zip(bars, bars[1:]):
        same_session = b.session_open_at == a.session_open_at
        if (b.bar_end <= a.bar_end or same_session and b.bar_end - a.bar_end != MINUTE
                or not same_session and b.bar_end - b.session_open_at != MINUTE):
            raise ValueError('JM_REVIEW01_REPLAY_MINUTE_GAP')
    endpoints = {bar.bar_end: bar for bar in bars}
    last_30m = datetime.fromisoformat(pairs['30m'][-1][-1]['bar_end'])
    if (bars[0].bar_end - bars[0].session_open_at != MINUTE or bars[0].bar_end <= anchor.execution.bar.bar_end
            or bars[-1].bar_end != last_30m + MINUTE):
        raise ValueError('JM_REVIEW01_REPLAY_SESSION_BOUNDARY')
    for frequency, series in pairs.items():
        count = {'15m': 15, '30m': 30}[frequency]
        for _, current in series:
            end = datetime.fromisoformat(current['bar_end'])
            span = tuple(endpoints.get(end - MINUTE * lag) for lag in range(count - 1, -1, -1))
            if any(bar is None for bar in span) or any(str(bar.trading_day) != current['trading_day'] for bar in span):
                raise ValueError('JM_REVIEW01_REPLAY_DECISION_MINUTE_UNPROVEN')
            rolled = (span[0].open, max(bar.high for bar in span), min(bar.low for bar in span),
                      span[-1].close, sum(bar.volume for bar in span))
            if rolled != tuple(Decimal(current[field]) for field in ('open', 'high', 'low', 'close', 'volume')):
                raise ValueError('JM_REVIEW01_REPLAY_AGGREGATED_OHLCV_MISMATCH')


def _sync_minute(account, state, minute):
    fill_count, event_count = len(account.fills), len(account.order_events)
    account.apply(MinuteBatch((minute,)))
    for event in account.order_events[event_count:]:
        if (state.pending_entry and event.decision_id == state.pending_entry.decision_id
                and event.status in ('REJECTED', 'CANCELLED', 'EXPIRED')):
            state = apply_entry_cancellation(state, event)
    for fill in account.fills[fill_count:]:
        state = apply_jm_research_fill(state, fill)
    pending = account.pending_exits.get(blind.CONTRACT)
    if pending and (state.exit_state is None or pending != state.exit_state.pending):
        state = apply_account_protection(state, pending)
    position = account.positions.get(blind.CONTRACT)
    if state.quantity != (position.quantity if position else 0):
        raise ValueError('JM_REVIEW01_REPLAY_RECONCILIATION')
    return state


def _filled_result(fill, rows):
    minute = rows[fill.bar_end]
    bar, terms = minute.execution.bar, minute.execution.facts
    if abs(fill.price - bar.close) % terms.tick_size:
        raise ValueError('JM_REVIEW01_REPLAY_FILL_PRICE_OFF_TICK')
    return {**asdict(fill), 'reference_minute_close': bar.close,
            'absolute_slippage_points': abs(fill.price - bar.close), 'tick_size': terms.tick_size,
            'contract_multiplier': terms.multiplier, 'execution_fact_source': terms.source_id}


def _run_case(case, anchor, tape, pairs, run_id, *, allow_inference):
    raw_provenance = case['provenance']
    options = entry_options(case['context'], case['daily_context'], {
        '15m.json': raw_provenance['m15_prefix_source_sha256'], '1d.json': raw_provenance['daily_prefix_source_sha256'],
    })
    observation = options.pop('observation')
    frame = DecisionFrame(observation.confirmed_at, entry=observation)
    options.update(use_inner_support_assumption=allow_inference, use_ema_shape_assumption=allow_inference)
    starting = DecisionState(blind.PRODUCT, blind.CONTRACT)
    initial = advance_jm_research(starting, frame, **options)
    equal = advance_jm_research(starting, frame, volume_scenario='EQUAL_PREVIOUS', **options)
    if equal.decision.state.pending_entry is not None:
        raise ValueError('JM_REVIEW01_REPLAY_COUNTERFACTUAL_INTENT')
    state = initial.decision.state
    account = OriginalAccount(run_id, ResearchPolicy((blind.PRODUCT,)))
    account.apply(MinuteBatch((anchor,)))
    if state.pending_entry:
        intent = state.pending_entry
        request = OpenRequest(intent.decision_id, intent.product, intent.contract, intent.side, blind.OPEN_LOTS,
                              intent.confirmed_at, observation.close - blind.RISK_PROBE, intent.decision_id)
        account.apply(SubmitOpenings(intent.confirmed_at, (request,)))
        if account.order_events[-1].status == 'REJECTED':
            state = apply_entry_cancellation(state, account.order_events[-1])
    decision_points = {
        datetime.fromisoformat(current['bar_end']): (frequency, previous, current)
        for frequency, series in pairs.items() for previous, current in series
    }
    trace = []
    for minute in tape:
        state = _sync_minute(account, state, minute)
        at = minute.execution.bar.bar_end
        if at not in decision_points:
            continue
        frequency, previous, current = decision_points[at]
        if state.period is None or state.period.active_frequency != frequency:
            trace.append({'bar_end': at, 'frequency': frequency, 'status': 'NO_ACTIVE_BASIS_INPUT',
                          'quantity': state.quantity, 'active_basis': state.period.active_frequency if state.period else None})
            continue
        confirmed = max(at, minute.received_at) + blind.TIME_TICK
        fact = blind.technical_observation((previous, current), frequency, confirmed)
        options = {}
        floating, mark_at = None, None
        if frequency == '30m' and blind.CONTRACT not in account.unproven_marks:
            mark_at = minute.received_at
            terms = minute.execution.facts
            floating = sum((minute.execution.bar.close - lot.price) * lot.quantity * terms.multiplier
                           for lot in account.positions[blind.CONTRACT].lots)
            options['active_bar_started_at'] = max(datetime.fromisoformat(previous['bar_end']), minute.execution.bar.session_open_at)
        step = advance_jm_research(state, DecisionFrame(confirmed, exit=fact, gross_floating=floating, mark_at=mark_at),
                                   **options).decision
        state = step.state
        if step.status == 'EXIT_INTENT':
            account.apply(SubmitExit(step.exit))
        trace.append({'bar_end': fact.bar_end, 'confirmed_at': fact.confirmed_at, 'frequency': frequency,
                      'close': fact.close, 'quantity': state.quantity, **blind.decision_view(step)})
    rows = {r.execution.bar.bar_end: r for r in tape}
    return {'run_id': account.run_id, 'input_mode': 'OPT_IN_MARKET_ASSUMPTIONS' if allow_inference else 'STRICT_MARKET_ONLY',
            'actual_entry': asdict(initial.entry), 'equal_volume_counterfactual': asdict(equal.entry),
            'trace': trace, 'orders': [asdict(e) for e in account.order_events],
            'simulated_fills': [_filled_result(f, rows) for f in account.fills],
            'remaining_quantity': state.quantity, 'pending_entry': asdict(state.pending_entry) if state.pending_entry else None,
            'pending_exit': asdict(state.exit_state.pending) if state.exit_state and state.exit_state.pending else None,
            'cash': account.cash, 'equity': account.equity(), 'net_equity_change': account.equity() - account.policy.initial_cash}


def replay(root):
    case, frozen, anchor, tape, pairs, hashes = _read_tape(root)
    return blind._wire({
        'mode': 'POST_REVIEW01_RESEARCH_REPLAY', 'case': CASE, 'contract': blind.CONTRACT,
        'original_blind_scoring': False, 'historical_time_basis': 'SEALED_HISTORICAL_COMPLETION_CLOCK_PROXY',
        'prior_frozen_status': frozen['status'], 'source_sha256': hashes, 'execution_minutes': len(tape),
        'reconciled_execution_ohlcv_bars': {freq: len(series) for freq, series in pairs.items()},
        'anchor': anchor.execution.bar.bar_end, 'first_execution_minute': tape[0].execution.bar.bar_end,
        'last_execution_minute': tape[-1].execution.bar.bar_end, 'automatic_price_stop': False,
        'risk_budget_probe_points': blind.RISK_PROBE,
        'strict': _run_case(case, anchor, tape, pairs, f'{CASE}-jm-review01-strict', allow_inference=False),
        'opt_in': _run_case(case, anchor, tape, pairs, f'{CASE}-jm-review01-opt-in', allow_inference=True),
    })


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--archive', type=Path, default=blind.OUTPUT)
    p.add_argument('--output', type=Path)
    args = p.parse_args()
    raw = blind.encoded(replay(args.archive))
    if args.output:
        blind.publish(args.output, raw)
        print(args.output)
    else:
        print(raw.decode(), end='')


if __name__ == '__main__':
    main()
