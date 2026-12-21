"""Offline actual-bar JM2605 training replay using a frozen learned-entry model."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
import gzip
import json
from pathlib import Path

from app.market_data.aggregation import SessionWindow, expected_intraday_ends
from guiyi_quant.indicators.subing_macd import cross_point
from guiyi_quant import subing_original_learned_entry as entry
from guiyi_quant import subing_original_position_v3 as holding
from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, OriginalAccount, ResearchPolicy, replay_account
from guiyi_quant.subing_original.account import SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.decision import DecisionFrame, DecisionState, apply_account_protection, apply_entry_cancellation
from guiyi_quant.subing_original.entry import EntryIntent
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_account_witness as minutes
from scripts.research import subing_original_full_blind_holding as blind
from scripts.research import subing_original_jm_calibration as archive
from scripts.research import subing_original_review02_holding as structures
from scripts.research.subing_original_entry_study import _to_market

MODEL_SHA = '7378c15825633d1e34b4a792ac3b4ff90d383c7024e6c08b7322104312b48938'
MODEL = archive.ROOT / 'output/subing-original-entry-study/model.json'
OUTPUT = archive.ROOT / 'output/subing-original-training-chain'
THROUGH = date(2026, 2, 5)
RUN_ID = 'jm2605-learned-original-training-chain'
FREQS = ('15m', '30m', '60m')
D = Decimal


def end(row):
    return datetime.fromisoformat(row['bar_end'])


def _wire(value):
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False, default=str))


def load_inputs():
    model = entry.load_entry_model(json.loads(MODEL.read_bytes()), expected_sha256=MODEL_SHA)
    rows, rank, hashes = archive.load_source()
    extra, extra_hashes = structures.read_archive()
    if rows != extra or hashes['15m.json'] != extra_hashes['15m.json'] or rank['selected_through'] < THROUGH.isoformat():
        raise ValueError('TRAINING_BAR_ARCHIVE_BINDING')
    since = date.fromisoformat(rank['selected_since'])
    if since > THROUGH or any(date.fromisoformat(rows[freq][-1]['trading_day']) != THROUGH for freq in FREQS):
        raise ValueError('TRAINING_BAR_SCOPE')
    return model, rows, since, {**extra_hashes, 'learned_model_file': archive.digest(MODEL)}


def _date_range(since, through):
    return tuple(since + timedelta(days=n) for n in range((through - since).days + 1))


def collect_minutes(source, since, rows, *, through=THROUGH):
    """Capture verified MDS 1m and archived execution terms within the approved dates."""
    if (since, through) not in ((date(2025, 12, 5), THROUGH), (date(2026, 3, 4), date(2026, 4, 10))):
        raise ValueError('TRAINING_MINUTE_UNREGISTERED_WINDOW')
    canonical = source.market
    calendar = canonical.calendar_day_facts(symbol=blind.PRODUCT, since=since, through=through)
    if tuple(day for day, _ in calendar) != _date_range(since, through):
        raise ValueError('TRAINING_CALENDAR_SCOPE_UNPROVEN')
    days = tuple(day for day, opened in calendar if opened)
    archive_days = {date.fromisoformat(row['trading_day']) for row in rows['15m'] if row['trading_day'] >= since.isoformat()}
    if set(days) != archive_days:
        raise ValueError('TRAINING_BAR_ARCHIVE_CALENDAR_MISMATCH')
    owners, terms, params = minutes.archive_days(source.archive, (blind.PRODUCT,), days)
    buckets = defaultdict(list)
    day_proofs = []
    for day in days:
        try:
            windows, owner = source.schedule(day)
            if owner != blind.CONTRACT or owners.get((blind.PRODUCT, day)) != owner:
                day_proofs.append({'day': day, 'status': 'RANK1_IDENTITY_UNPROVEN'})
                continue
            term = terms.get((owner, day))
            if term is None or any(bound is None for bound in term[1:]):
                day_proofs.append({'day': day, 'status': 'PHYSICAL_EXECUTION_TERMS_OR_BOUNDS_UNPROVEN'})
                continue
            minutes._contract_day(canonical, buckets, day_proofs, terms, blind.PRODUCT, owner, day, rank1=True)
            day_proofs[-1]['sessions'] = tuple(asdict(window) for window in windows)
        except minutes.DATA_ERRORS as exc:
            day_proofs.append({'day': day, 'status': 'CANONICAL_1M_UNPROVEN', 'reason': minutes.diagnostic(exc)})
    tape = tuple(values[0] for _, values in sorted(buckets.items()))
    if len(day_proofs) != len(days) or any(len(items) != 1 for items in buckets.values()):
        raise ValueError('TRAINING_MINUTE_DAY_COVERAGE')
    return tape, day_proofs, params


def golden(previous, current):
    # Use completed DIF and DEA directly. Structure confirmation is a later management event.
    a, b = ((structures.dec(row, 'dif'), structures.dec(row, 'dea')) for row in (previous, current))
    return cross_point(a, *b).cross == 'GOLDEN'


def _decision_rows(rows, since, source):
    events, selections, structures_at = defaultdict(dict), {}, {}
    for freq in FREQS:
        tape = rows[freq]
        points = structures.factor_points(tape, freq)
        for i in range(1, len(tape)):
            previous, current = tape[i - 1], tape[i]
            if date.fromisoformat(current['trading_day']) < since:
                continue
            at = end(current)
            events[at][freq] = (previous, current)
            structures_at[(freq, at)] = points[i]
            if freq != '15m' or not golden(previous, current):
                continue
            daily = [row for row in rows['1d'] if row['trading_day'] < current['trading_day'] and end(row) < at][-3:]
            chart = {'context': tape[i - 27:i + 1], 'daily_context': daily, 'cutoff': current['bar_end']}
            selections[at] = _to_market(chart, source)
    return events, selections, structures_at


def _validate_overlapping_bars(events, tape, sessions_by_day):
    verified = set()
    good_days = set(sessions_by_day)
    by_end = {row.execution.bar.bar_end: row.execution.bar for row in tape}
    if len(by_end) != len(tape):
        raise ValueError('TRAINING_AGGREGATE_DUPLICATE_MINUTE')
    delivered = defaultdict(list)
    for candle in by_end.values():
        if candle.trading_day not in good_days:
            raise ValueError('TRAINING_AGGREGATE_UNCERTIFIED_EXECUTION_DAY')
        delivered[candle.trading_day, candle.session_open_at].append(candle.bar_end)
    expected = set()
    expected_sessions = {(day, window.start): window for day, windows in sessions_by_day.items() for window in windows}
    if ({day for day, _ in expected_sessions} != good_days or set(delivered) != set(expected_sessions)
            or len(expected_sessions) != sum(map(len, sessions_by_day.values()))):
        raise ValueError('TRAINING_AGGREGATE_CERTIFIED_SESSION_MISMATCH')
    for identity, window in expected_sessions.items():
        if tuple(sorted(delivered[identity])) != expected_intraday_ends((window,), '1m'):
            raise ValueError(f'TRAINING_AGGREGATE_SOURCE_MINUTE_SCOPE {identity[0].isoformat()}')
        expected.update((freq, stamp) for freq in FREQS for stamp in expected_intraday_ends((window,), freq))
    for at, frames in sorted(events.items()):
        for freq, (previous, current) in frames.items():
            day = date.fromisoformat(current['trading_day'])
            if day not in good_days:
                continue
            candle = by_end.get(at)
            if candle is None or candle.trading_day != day:
                raise ValueError('TRAINING_AGGREGATE_ENDPOINT_UNPROVEN')
            left = max(candle.session_open_at, end(previous))
            age = int((at - left) / timedelta(minutes=1))
            span = tuple(by_end.get(left + timedelta(minutes=i)) for i in range(1, age + 1))
            if not span or any(row is None or row.session_open_at != candle.session_open_at for row in span):
                raise ValueError('TRAINING_AGGREGATE_MINUTE_GAP')
            rolled = (span[0].open, max(row.high for row in span), min(row.low for row in span), span[-1].close,
                      sum(row.volume for row in span))
            if rolled != tuple(D(current[key]) for key in ('open', 'high', 'low', 'close', 'volume')):
                raise ValueError(f'TRAINING_AGGREGATE_OHLCV_MISMATCH {freq} {at.isoformat()}')
            verified.add((freq, at))
    missing = sorted(expected - verified, key=lambda row: (row[1], row[0]))
    extra = sorted(verified - expected, key=lambda row: (row[1], row[0]))
    if missing or extra:
        raise ValueError(f'TRAINING_AGGREGATE_ENDPOINT_COVERAGE missing={len(missing)} first={missing[:1]} extra={len(extra)} first={extra[:1]}')
    return verified


def _minute(account, state, observation):
    filled, orders = len(account.fills), len(account.order_events)
    account.apply(MinuteBatch((observation,)))
    for event in account.order_events[orders:]:
        if (state.pending_entry and event.decision_id == state.pending_entry.decision_id
                and event.status in ('REJECTED', 'EXPIRED', 'CANCELLED')):
            state = apply_entry_cancellation(state, event)
    for fill in account.fills[filled:]:
        state = holding.apply_jm_research_fill(state, fill)
    pending = account.pending_exits.get(blind.CONTRACT)
    if pending is not None and (state.exit_state is None or pending != state.exit_state.pending):
        state = apply_account_protection(state, pending)
    position = account.positions.get(blind.CONTRACT)
    if state.quantity != (position.quantity if position else 0):
        raise ValueError('TRAINING_ACCOUNT_POSITION_DISAGREEMENT')
    return state


def _manage(account, state, minute, freq, pair, evidence):
    previous, current = pair
    at = minute.execution.bar.bar_end
    when = max(at, minute.received_at) + blind.TIME_TICK
    context = tuple({**row, 'ema21': row['ema']} for row in pair)
    bar = blind.technical_observation(context, freq, when)
    options = {'previous_close': D(previous['close']), 'structure_point': evidence}
    floating, mark_at = None, None
    if freq == '30m':
        options['active_bar_started_at'] = max(end(previous), minute.execution.bar.session_open_at)
        if blind.CONTRACT not in account.unproven_marks:
            floating = sum((minute.execution.bar.close - lot.price) * lot.quantity * minute.execution.facts.multiplier
                           for lot in account.positions[blind.CONTRACT].lots)
            mark_at = minute.received_at
    decision = holding.advance_jm_research(state, DecisionFrame(when, exit=bar, gross_floating=floating, mark_at=mark_at),
                                           **options).decision
    if decision.status == 'EXIT_INTENT':
        account.apply(SubmitExit(decision.exit))
    return decision.state, {
        'bar_end': at, 'frequency': freq, 'close': bar.close, 'ema21': bar.ema21, 'previous_low': bar.previous_low,
        'bar_confirmed_at': when, 'quantity': decision.state.quantity, **blind.decision_view(decision),
    }


def _open(account, state, intent, close):
    request = OpenRequest(intent.decision_id, intent.product, intent.contract, intent.side, blind.OPEN_LOTS,
                          intent.confirmed_at, close - blind.RISK_PROBE, intent.decision_id)
    account.apply(SubmitOpenings(intent.confirmed_at, (request,)))
    if blind.CONTRACT not in account.pending_opens:
        return state, account.order_events[-1].reason
    return replace(state, as_of=intent.confirmed_at, pending_entry=intent), 'OPEN_ORDER_PENDING_AFTER_SIGNAL'


def _offline_intent(forecast, facts, *, run_id=RUN_ID):
    if forecast.status != 'OPEN' or forecast.counterfactual:
        return None
    f = facts.cross
    if f.scope != (entry.ChartScope(blind.PRODUCT, '15m', 'LONG')) or f.contract != blind.CONTRACT:
        raise ValueError('TRAINING_RESEARCH_ENTRY_SCOPE')
    identity = f'{run_id}:SIMULATION_ONLY:{f.bar_end.astimezone(UTC).isoformat()}'
    return EntryIntent(identity, f.scope.product, f.contract, f.scope.side, f.confirmed_at,
                       f.scope.frequency, f.bar_end, date.fromisoformat(facts.trading_day))


def apply_signal(account, state, model, facts, at, day):
    if (facts.cross.bar_end != at or facts.cross.confirmed_at > at or str(day) != facts.trading_day
            or account.last_at != at or account.day != day):
        raise ValueError('RESEARCH_SIGNAL_CLOCK')
    forecast = entry.evaluate_learned_entry(model, facts, as_of=at)
    intent = _offline_intent(forecast, facts, run_id=account.run_id)
    row = {'bar_end': at, 'day': day, 'signal': asdict(forecast), 'quantity_before': state.quantity}
    if state.quantity or state.pending_entry:
        row['applied'] = 'EXISTING_POSITION_OR_ORDER'
    elif intent is None:
        row['applied'] = forecast.status
    elif state.as_of is not None and state.as_of >= intent.confirmed_at:
        row['applied'] = 'ACCOUNT_EVENT_AT_SIGNAL_CLOCK'
    else:
        state, row['applied'] = _open(account, state, intent, facts.cross.close)
        row['simulation_only_intent_id'] = intent.decision_id
    return state, row


def _account_check(account, checkpoint):
    whole = replay_account(account.run_id, account.policy, account.tape)
    restarted = replay_account(account.run_id, account.policy, account.tape[:checkpoint])
    for item in account.tape[checkpoint:]:
        restarted.apply(item)
    expected = journal.digest(journal.projection(account))
    if any(journal.digest(journal.projection(other)) != expected for other in (whole, restarted)):
        raise ValueError('TRAINING_LEDGER_REPLAY_DIVERGENCE')
    return expected


def trade_chains(fills):
    chains = []
    active = None
    previous = None
    for row in fills:
        at = datetime.fromisoformat(str(row['fill_at']))
        quantity = row['quantity']
        if (type(quantity) is not int or quantity <= 0 or row['contract'] != blind.CONTRACT
                or previous is not None and previous > at):
            raise ValueError('TRAINING_FILL_SEQUENCE_IDENTITY')
        previous = at
        action = row['action']
        if action == 'OPEN':
            if active is not None:
                raise ValueError('TRAINING_NEW_OPEN_WHILE_HOLDING')
            active = {'open_intent_id': row['decision_id'], 'fills': [], 'remaining': quantity,
                      'gross': D(0), 'fees': D(0), 'status': 'OPEN'}
            chains.append(active)
        else:
            if active is None or action not in ('REDUCE', 'CLEAR') or quantity > active['remaining']:
                raise ValueError('TRAINING_EXIT_WITHOUT_OWNED_POSITION')
            active['remaining'] -= quantity
        active['fills'].append({**row, 'remaining_after_fill': active['remaining']})
        active['gross'] += D(str(row['gross']))
        active['fees'] += D(str(row['fee']))
        active['net'] = active['gross'] - active['fees']
        if active['remaining'] == 0:
            active['status'] = 'CLOSED'
            active = None
    return chains


def _scope(rows, since, through, day_proofs, partial_day=False):
    by_day = {date.fromisoformat(str(row['day'])): row for row in day_proofs}
    if len(by_day) != len(day_proofs):
        raise ValueError('TRAINING_MINUTE_DAY_DUPLICATE')
    if not by_day or (min(by_day), max(by_day)) != (since, through):
        raise ValueError('TRAINING_MINUTE_WINDOW')
    good_days = {day for day, row in by_day.items() if row['status'] == 'VERIFIED'}
    sessions = {day: tuple(SessionWindow(datetime.fromisoformat(str(row['start'])), datetime.fromisoformat(str(row['end'])))
                           for row in by_day[day]['sessions']) for day in good_days}
    if any(not windows or by_day[day]['rank1'] is not True or by_day[day]['contract'] != blind.CONTRACT
           or by_day[day]['product'] != blind.PRODUCT for day, windows in sessions.items()):
        raise ValueError('TRAINING_SESSION_IDENTITY')
    for freq in (*FREQS, '1d'):
        seen = set()
        last = None
        for row in rows[freq]:
            day, at = date.fromisoformat(row['trading_day']), end(row)
            if at.utcoffset() is None or (last is not None and (at <= last[1] or day < last[0])):
                raise ValueError('TRAINING_BAR_ORDER')
            last = day, at
            if day < since:
                if since in sessions and at > sessions[since][0].start:
                    raise ValueError('TRAINING_WARMUP_OVERLAP')
                continue
            if day not in by_day or (day in sessions and not sessions[day][0].start < at <= sessions[day][-1].end):
                raise ValueError('TRAINING_BAR_OUT_OF_SCOPE')
            if freq == '1d' and day in sessions and (day in seen or at != sessions[day][-1].end):
                raise ValueError('TRAINING_DAILY_ENDPOINT')
            seen.add(day)
        expected = set(by_day) - ({through} if freq == '1d' and partial_day else set())
        if seen != expected:
            raise ValueError('TRAINING_MISSING_TRADING_DAY')
    return by_day, good_days, sessions


def replay(model, rows, since, source, tape, day_proofs, *, run_id=RUN_ID, policy=None, through=THROUGH,
           partial_day=False):
    by_day, good_days, sessions = _scope(rows, since, through, day_proofs, partial_day)
    events, signals, structures_at = _decision_rows(rows, since, source)
    verified = _validate_overlapping_bars(events, tape, sessions)
    account = OriginalAccount(run_id, policy or ResearchPolicy((blind.PRODUCT,)))
    state = DecisionState(blind.PRODUCT, blind.CONTRACT)
    minutes_by_day = defaultdict(list)
    for item in tape:
        minutes_by_day[item.execution.bar.trading_day].append(item)
    interruption, checkpoint = None, None
    trace, candidates = [], {}
    for day, proof in sorted(by_day.items()):
        if day not in good_days:
            if state.quantity or state.pending_entry:
                interruption = {'trading_day': day, 'reason': proof['status'], 'quantity': state.quantity,
                                'pending_entry': state.pending_entry.decision_id if state.pending_entry else None,
                                'pending_exit': state.exit_state.pending.intent_id if state.exit_state and state.exit_state.pending else None}
                break
            continue
        for minute in minutes_by_day[day]:
            state = _minute(account, state, minute)
            at = minute.execution.bar.bar_end
            active = state.period.active_frequency if state.period else None
            if at in signals:
                state, candidates[at] = apply_signal(account, state, model, signals[at], at, day)
                if checkpoint is None and state.pending_entry:
                    checkpoint = len(account.tape)
            if active and active in events.get(at, {}):
                if (active, at) not in verified:
                    raise ValueError('TRAINING_ACTIVE_BASIS_WITHOUT_PHYSICAL_MINUTES')
                state, item = _manage(account, state, minute, active, events[at][active], structures_at[active, at])
                trace.append(item)
    for at, facts in signals.items():
        if at not in candidates:
            reason = 'SESSION_AFTER_EXECUTION_INTERRUPTION' if interruption is not None else 'MDS_EXECUTION_INPUT_ABSENT'
            day = date.fromisoformat(facts.trading_day)
            forecast = entry.evaluate_learned_entry(model, facts, as_of=at)
            candidates[at] = {'bar_end': at, 'day': day, 'signal': asdict(forecast), 'applied': reason,
                              'execution_day_status': by_day[day]['status']}
    actual_rows = tuple(candidates[key] for key in sorted(candidates))
    account_hash = _account_check(account, checkpoint if checkpoint is not None else len(account.tape) // 2)
    if account.cash != account.policy.initial_cash + sum((row.gross - row.fee for row in account.fills), D(0)):
        raise ValueError('TRAINING_ACCOUNT_CASH_MISMATCH')
    report = {
        'run_id': run_id, 'mode': ('OPENED_TRAINING_REPLAY_ONLY' if run_id == RUN_ID else 'OFFLINE_CLOCK_CHECK'),
        'original_blind_scoring': False, 'contract': blind.CONTRACT, 'since': since, 'through': through,
        'model_sha256': model.model_sha256, 'source_sha256': source,
        'research_position_quantity': blind.OPEN_LOTS, 'risk_budget_probe_points': blind.RISK_PROBE,
        'automatic_price_stop': False, 'research_account_policy': asdict(account.policy),
        'minute_count': len(tape), 'execution_minutes_applied': sum(isinstance(item, MinuteBatch) for item in account.tape),
        'verified_ohlcv_count': Counter(sorted(freq for freq, _ in verified)), 'minute_days': day_proofs,
        'derived_endpoint_check': 'EXACT_BIDIRECTIONAL_AGAINST_VERIFIED_MINUTE_SESSIONS',
        'signal_counts': Counter(row['signal']['status'] for row in actual_rows),
        'application_counts': Counter(row['applied'] for row in actual_rows), 'candidates': actual_rows,
        'holding_trace': trace, 'fills': [asdict(f) for f in account.fills], 'final': journal.projection(account),
        'account_projection_sha256': account_hash, 'remaining_quantity': state.quantity, 'interruption': interruption,
        'clock': 'HISTORICAL_COMPLETED_ENDPOINT_PROXY',
        'entry_simulation_clock': 'AFTER_ANSWER_RESEARCH_ONLY; MODEL_TRAINING_OCCURRED_AFTER_REPLAYED_MARKET_DATES',
        'simulated_net_equity_change': account.equity() - account.policy.initial_cash,
    }
    return account, report


def capture(output):
    model, rows, since, source = load_inputs()
    with blind.readonly_source(blind.ARCHIVE) as mds:
        tape, day_proofs, terms = collect_minutes(mds, since, rows)
    account, report = replay(model, rows, since, source, tape, day_proofs)
    output.mkdir(parents=True, exist_ok=False)
    _write(output / 'report.json', report | {'execution_parameter_sources': terms})
    with (output / 'account-tape.jsonl.gz').open('xb') as file, gzip.GzipFile(filename='', mode='wb', fileobj=file, mtime=0) as pack:
        for item in account.tape:
            pack.write((json.dumps(journal._record(item), ensure_ascii=False, allow_nan=False) + '\n').encode())
    write_chain_index(output)
    print(json.dumps(_wire({key: report[key] for key in ('signal_counts', 'application_counts', 'remaining_quantity', 'interruption',
                                                        'minute_count', 'simulated_net_equity_change')}), ensure_ascii=False))


def _write(path, data):
    with path.open('x', encoding='utf-8') as stream:
        json.dump(_wire(data), stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')


def write_chain_index(output):
    report_path = output / 'report.json'
    report = json.loads(report_path.read_bytes())
    chains = trade_chains(report['fills'])
    total_net = sum((item['net'] for item in chains), D(0))
    if (sum(item['remaining'] for item in chains) != report['remaining_quantity']
            or not report['remaining_quantity'] and total_net != D(report['simulated_net_equity_change'])):
        raise ValueError('TRAINING_CHAIN_ACCOUNT_RECONCILIATION')
    _write(output / 'chains.json', {
        'mode': 'OPENED_TRAINING_REPLAY_ONLY', 'original_blind_scoring': False,
        'report_sha256': archive.digest(report_path), 'account_tape_sha256': archive.digest(output / 'account-tape.jsonl.gz'),
        'model_sha256': report['model_sha256'], 'realized_net': total_net, 'trades': chains,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    args = parser.parse_args()
    capture(args.output)


if __name__ == '__main__':
    main()
