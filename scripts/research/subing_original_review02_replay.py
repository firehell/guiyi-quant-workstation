"""Replay the already opened 3/2 JM2605 chain with entry V6 and holding V4."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from pathlib import Path

from guiyi_quant import subing_original_entry_v6 as entry
from guiyi_quant import subing_original_jm_research_v4 as holding
from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy
from guiyi_quant.subing_original.account import SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, apply_account_protection, apply_entry_cancellation
from scripts.research import subing_original_full_blind_holding as blind
from scripts.research import subing_original_review01_replay as prior
from scripts.research.subing_original_jm_entry_v5 import entry_options


def _opening(case, anchor, run_id, *, allow_inference):
    source = case['provenance']
    options = entry_options(case['context'], case['daily_context'], {
        '15m.json': source['m15_prefix_source_sha256'], '1d.json': source['daily_prefix_source_sha256'],
    })
    observation = options.pop('observation')
    options |= {'use_inner_support_assumption': allow_inference, 'use_ema_shape_assumption': allow_inference}
    frame = DecisionFrame(observation.confirmed_at, entry=observation)
    empty = DecisionState(blind.PRODUCT, blind.CONTRACT)
    actual = holding.advance_jm_research(empty, frame, **options)
    equal = holding.advance_jm_research(empty, frame, **options, volume_scenario='EQUAL_PREVIOUS')
    if equal.decision.state.pending_entry is not None:
        raise ValueError('JM_REVIEW02_REPLAY_COUNTERFACTUAL_INTENT')
    if actual.entry.policy != entry.POLICY or equal.entry.policy != entry.POLICY:
        raise ValueError('JM_REVIEW02_REPLAY_ENTRY_POLICY')
    account = OriginalAccount(run_id, ResearchPolicy((blind.PRODUCT,)))
    account.apply(MinuteBatch((anchor,)))
    state = actual.decision.state
    intent = state.pending_entry
    if intent is not None:
        request = OpenRequest(intent.decision_id, intent.product, intent.contract, intent.side, blind.OPEN_LOTS,
                              intent.confirmed_at, observation.close - blind.RISK_PROBE, intent.decision_id)
        account.apply(SubmitOpenings(intent.confirmed_at, (request,)))
        if account.order_events[-1].status == 'REJECTED':
            state = apply_entry_cancellation(state, account.order_events[-1])
    return account, state, actual.entry, equal.entry


def _management_step(state, account, minute, previous, current, frequency):
    at = minute.execution.bar.bar_end
    if state.period is None or state.period.active_frequency != frequency:
        return state, {'bar_end': at, 'frequency': frequency, 'status': 'NO_ACTIVE_BASIS_INPUT',
                       'quantity': state.quantity, 'active_basis': state.period.active_frequency if state.period else None}
    observed = max(at, minute.received_at) + blind.TIME_TICK
    bar = blind.technical_observation((previous, current), frequency, observed)
    options = {'previous_close': Decimal(previous['close'])}
    floating, marked_at = None, None
    if frequency == '30m' and blind.CONTRACT not in account.unproven_marks:
        marked_at = minute.received_at
        terms = minute.execution.facts
        floating = sum((minute.execution.bar.close - lot.price) * lot.quantity * terms.multiplier
                       for lot in account.positions[blind.CONTRACT].lots)
        options['active_bar_started_at'] = max(datetime.fromisoformat(previous['bar_end']),
                                               minute.execution.bar.session_open_at)
    frame = DecisionFrame(observed, exit=bar, gross_floating=floating, mark_at=marked_at)
    decision = holding.advance_jm_research(state, frame, **options).decision
    if decision.status == 'EXIT_INTENT':
        account.apply(SubmitExit(decision.exit))
    return decision.state, {'bar_end': at, 'confirmed_at': observed, 'frequency': frequency,
                            'close': bar.close, 'quantity': decision.state.quantity, **blind.decision_view(decision)}


def _sync_minute(account, state, minute):
    fill_count, event_count = len(account.fills), len(account.order_events)
    account.apply(MinuteBatch((minute,)))
    for event in account.order_events[event_count:]:
        if (state.pending_entry and event.decision_id == state.pending_entry.decision_id
                and event.status in ('REJECTED', 'CANCELLED', 'EXPIRED')):
            state = apply_entry_cancellation(state, event)
    for fill in account.fills[fill_count:]:
        state = holding.apply_jm_research_fill(state, fill)
    pending = account.pending_exits.get(blind.CONTRACT)
    if pending and (state.exit_state is None or pending != state.exit_state.pending):
        state = apply_account_protection(state, pending)
    position = account.positions.get(blind.CONTRACT)
    if state.quantity != (position.quantity if position else 0):
        raise ValueError('JM_REVIEW02_REPLAY_RECONCILIATION')
    return state


def _run(case, anchor, tape, pairs, run_id, *, allow_inference):
    account, state, actual, equal = _opening(case, anchor, run_id, allow_inference=allow_inference)
    checkpoints = {datetime.fromisoformat(current['bar_end']): (previous, current, freq)
                   for freq, pair in pairs.items() for previous, current in pair}
    trace = []
    for minute in tape:
        state = _sync_minute(account, state, minute)
        at = minute.execution.bar.bar_end
        if at in checkpoints:
            state, snapshot = _management_step(state, account, minute, *checkpoints[at])
            trace.append(snapshot)
    marks = {r.execution.bar.bar_end: r for r in tape}
    return {
        'run_id': account.run_id, 'input_mode': 'OPT_IN_MARKET_ASSUMPTIONS' if allow_inference else 'STRICT_MARKET_ONLY',
        'actual_entry': asdict(actual), 'equal_volume_counterfactual': asdict(equal), 'trace': trace,
        'orders': [asdict(event) for event in account.order_events],
        'simulated_fills': [prior._filled_result(fill, marks) for fill in account.fills],
        'management_wait_evidence': [point for point in trace if point['status'] == 'WAIT_EVIDENCE'],
        'remaining_quantity': state.quantity, 'pending_entry': asdict(state.pending_entry) if state.pending_entry else None,
        'pending_exit': asdict(state.exit_state.pending) if state.exit_state and state.exit_state.pending else None,
        'cash': account.cash, 'equity': account.equity(), 'net_equity_change': account.equity() - account.policy.initial_cash,
    }


def replay(root):
    case, frozen, anchor, tape, pairs, hashes = prior._read_tape(root)
    return blind._wire({
        'mode': 'POST_REVIEW02_RESEARCH_REPLAY', 'case': prior.CASE, 'contract': blind.CONTRACT,
        'entry_policy': entry.POLICY, 'holding_policy': holding.POLICY, 'original_blind_scoring': False,
        'historical_time_basis': 'SEALED_HISTORICAL_COMPLETION_CLOCK_PROXY',
        'prior_frozen_status': frozen['status'], 'source_sha256': hashes,
        'code_sha256': {Path(module.__file__).name: blind.digest(Path(module.__file__).read_bytes())
                        for module in (prior, entry, holding)},
        'execution_minutes': len(tape), 'reconciled_execution_ohlcv_bars': {freq: len(pair) for freq, pair in pairs.items()},
        'anchor': anchor.execution.bar.bar_end, 'first_execution_minute': tape[0].execution.bar.bar_end,
        'last_execution_minute': tape[-1].execution.bar.bar_end, 'automatic_price_stop': False,
        'risk_budget_probe_points': blind.RISK_PROBE,
        'structure_scope': 'NO_INDEPENDENT_RANGE_OR_DIVERGENCE_PROOF_WAS_ATTACHED_TO_THIS_SEALED_PATH',
        'strict': _run(case, anchor, tape, pairs, f'{prior.CASE}-jm-review02-strict', allow_inference=False),
        'opt_in': _run(case, anchor, tape, pairs, f'{prior.CASE}-jm-review02-opt-in', allow_inference=True),
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archive', type=Path, default=blind.OUTPUT)
    parser.add_argument('--output', type=Path)
    args = parser.parse_args()
    raw = blind.encoded(replay(args.archive))
    if args.output:
        blind.publish(args.output, raw)
        print(args.output)
    else:
        print(raw.decode(), end='')


if __name__ == '__main__':
    main()
