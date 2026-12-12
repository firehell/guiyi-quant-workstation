"""Verify R6 evidence and audit each opened JM2605 simulation episode."""

from __future__ import annotations

import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal as D
import gzip
from hashlib import sha256
import json
from pathlib import Path

from app.backtest_center.codec import digest
from app.market_data.research_inputs import _wire
from guiyi_quant.subing_original.account import MinuteBatch, OriginalAccount, ResearchPolicy, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original_position_v2 import size_from_stop_risk
from guiyi_quant.subing_original_position_v3 import first_reduction_quantity
from guiyi_quant.subing_one_lot.portfolio import required_margin
from scripts.research import subing_original_account_journal as journal
from scripts.research import subing_original_review03_answers as batch03
from scripts.research.subing_original_evidence import ARCHIVE, FIRST, _first
from scripts.research.subing_original_training_chain import trade_chains


ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / 'output/subing-original-training-chain/verified'
OUTPUT = ROOT / 'output/subing-original-discipline-10/sizing'
WINDOW = (date(2025, 12, 5), date(2026, 2, 5))
PINNED = {
    'report.json': '7ea2a3fd9db61f98f712c089f3b14ee26dd9eb621c98574f555eee3b1c95d63b',
    'chains.json': '2529dd35e5b7c7d2e7b5822fb7dee56759289be2211bee1fdc67064d148b59e9',
    'account-tape.jsonl.gz': '6b825a57b15ce7d6f0bd78e9a378d6157ac2412ec70e7b6f1d7c12f0de7af8a7',
}
INTERVIEWS = {
    'owner-response-24.json': '4c3ec82e793399875e2c9042b584c266330ad84243d86d0cc97f76afbe590d30',
    'owner-response-25.json': '0f2d5774e33bb8cd546196c5a04a2ca8ae0f48a93831b9b909e65de86c551026',
}
COURSES = ('c003_r01', 'c004_r04', 'c005_r01', 'c008_r03', 'c008_r04', 'c009_r01', 'c009_r03',
           'c012_r03', 'c013_r03', 'c020_r03', 'c020_r04')


def _verified(path, expected):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f'R6_SOURCE_DRIFT {path.name}')
    return raw


def source_notes():
    p1 = _first(ROOT)['answers']['P1']
    p3 = batch03.read_answers()['answers']['P3']
    if p1['status'] != p3['status'] or p3['status'] != 'APPROVED':
        raise ValueError('R6_APPROVAL_SCOPE')
    origin = ROOT / 'output/subing-phase1-20261021/jm-chart-01'
    interviews = {}
    for name, expected in INTERVIEWS.items():
        data = json.loads(_verified(origin / name, expected))
        if data['initial_lots'] != 4 or data['actual_fill_recorded'] or data['normal_add_enabled']:
            raise ValueError('R6_INTERVIEW_SCOPE')
        interviews[name] = {'sha256': expected, 'record': data}
    course_paths = {key: ARCHIVE / 'rules' / f'{key}.md' for key in COURSES}
    documents = tuple(ROOT / 'docs/research' / f'{name}.md' for name in (
        'subing-phase1-cases-20261021', 'subing-trading-demands', 'subing-original-discipline',
        'subing-original-baseline-inventory', 'subing-original-owner-calibration',
    ))
    tracks = {
        'P1': {'receipt_sha256': FIRST, 'response': p1['response']},
        'P3': {'receipt_sha256': batch03.ANSWERS_SHA256, 'response': p3['response']},
        'O6': interviews,
        'course_text': {
            key: {'path': str(path), 'sha256': sha256(path.read_bytes()).hexdigest(), 'audio_verified': False}
            for key, path in course_paths.items()
        },
        'local_documents': {
            str(path.relative_to(ROOT)): sha256(path.read_bytes()).hexdigest() for path in documents
        },
        'risk_numbers_by_scope': {
            'class_examples': '100万日损2万元、10万日损5000元、初学者单合约1000元分别举例；5%/10%原音待核',
            'owner_2026_11_08_early': '每品种1手，权益5%日亏，单手实际保证金2%单笔预算',
            'jm_one_lot_fixed2000': '100万本金、最多1手、单笔2000、日损5000，仅独立JM研究候选',
            'original_training_account': '100万本金、单笔5000、日损20000、保证金70%、1跳，冻结模拟合同',
            'original_owner_common_amount': None,
        },
        'anchor_examples': {
            'c009_r03': '焦煤小仓试空2100与后续区间锚例',
            'c013_r03': '铁矿同周期均线外约10点，非入场价固定距离',
            'c012_r03': '初始保护使用入场周期，亏损后不以日线远端均线放宽',
            'c020_r03_A1050': '调参考点而扩大指示距离限于已大幅盈利仓',
            'legacy_jm30_short': '旧镜像候选用信号均线和最高价较高者再加13点',
            'training_probe': '信号收盘减10点、仅开仓风险检验、无自动价格止损',
            'original_common_anchor': None,
        },
    }
    return tracks


def _policy(report):
    raw = report['research_account_policy']
    return ResearchPolicy(**{
        key: tuple(value) if key == 'products' else value if key == 'slippage_ticks' else D(value)
        for key, value in raw.items()
    })


def _fill_clock(row):
    return {**row, **{key: datetime.fromisoformat(row[key]).isoformat() for key in ('bar_end', 'fill_at')}}


def replay(report, raw):
    account = OriginalAccount(report['run_id'], _policy(report))
    minutes, requests, obligations = {}, {}, {}
    for line in gzip.decompress(raw).splitlines():
        command = journal._command(json.loads(line))
        account.apply(command)
        if isinstance(command, MinuteBatch):
            row, = command.rows
            bar = row.execution.bar
            if bar.physical_contract != 'JM2605' or not WINDOW[0] <= bar.trading_day <= WINDOW[1] or bar.bar_end in minutes:
                raise ValueError('R6_TRAINING_MINUTE_SCOPE')
            minutes[bar.bar_end] = row
        elif isinstance(command, SubmitOpenings):
            request, = command.requests
            requests[request.decision_id] = request
        elif isinstance(command, SubmitExit):
            obligations[command.obligation.intent_id] = command.obligation
    final = journal.projection(account)
    if (final != report['final'] or digest(final) != report['account_projection_sha256']
            or final['fills'] != [_fill_clock(row) for row in report['fills']] or len(minutes) != report['minute_count']
            or account.positions or account.pending_opens or account.pending_exits):
        raise ValueError('R6_TRAINING_ACCOUNT_PROJECTION')
    return account, minutes, requests, obligations


def _entry_attempt(request, signal, attempted, order, policy, probe_points):
    signal_bar = signal.execution.bar
    b, f = attempted.execution.bar, attempted.execution.facts
    ticks = policy.slippage_ticks * f.tick_size
    proposed_fill = b.close + ticks
    stop = request.risk_stop
    quantity = request.quantity
    entry_fee = f.fees.amount('open', proposed_fill, f.multiplier) * policy.fee_factor * quantity
    reserve_slippage = ticks * f.multiplier * quantity
    nominal_distance = signal_bar.close - stop
    if (
        request.side != 'LONG' or request.protective_stop or 'SIMULATION_ONLY' not in request.decision_id
        or nominal_distance != probe_points or signal_bar.confirmed_at != request.confirmed_at
        or signal.facts_known_at > request.confirmed_at or b.bar_end <= max(request.confirmed_at, attempted.facts_known_at)
        or attempted.received_at != order.at or f.multiplier != signal.execution.facts.multiplier
    ):
        raise ValueError('R6_ENTRY_CLOCK_OR_PROBE')
    if order.status == 'REJECTED' and (
        order.reason != 'SLIPPAGE_OUTSIDE_BAR' or b.low <= proposed_fill <= b.high
    ):
        raise ValueError('R6_REJECTION_UNEXPLAINED')
    nominal = size_from_stop_risk(
        risk_budget=policy.trade_risk_limit, stop_distance=nominal_distance, multiplier=f.multiplier,
    )
    distance_risk = (proposed_fill - stop) * f.multiplier * quantity
    total_reserved = distance_risk + entry_fee + reserve_slippage
    if order.status == 'FILLED' and (
        distance_risk <= 0 or total_reserved > policy.trade_risk_limit or not b.low <= proposed_fill <= b.high
    ):
        raise ValueError('R6_ADMITTED_RISK_OR_CANDLE')
    return {
        'decision_id': request.decision_id, 'signal_at': request.confirmed_at, 'signal_trading_day': signal_bar.trading_day,
        'signal_close': signal_bar.close, 'signal_source': signal_bar.source_identity,
        'signal_terms_known_at_proxy': signal.facts_known_at,
        'requested_quantity': quantity, 'risk_probe_price': stop, 'risk_probe_distance': probe_points,
        'protective_stop_active': request.protective_stop,
        'original_budget_and_anchor': 'UNKNOWN_NO_CONTEMPORANEOUS_ORIGINAL_PLAN',
        'nominal_probe_loss_at_signal': nominal_distance * f.multiplier * quantity,
        'probe_only_nominal_ceiling_lots': nominal.quantity, 'research_trade_risk_limit': policy.trade_risk_limit,
        'attempt_at': b.bar_end, 'attempt_trading_day': b.trading_day,
        'attempt_low': b.low, 'attempt_high': b.high, 'attempt_close': b.close,
        'attempt_volume': b.volume, 'attempt_source': b.source_identity,
        'attempt_known_at_proxy': attempted.facts_known_at, 'execution_source': f.source_id,
        'tick_size': f.tick_size, 'multiplier': f.multiplier, 'order_min': attempted.minimum_order,
        'order_max': attempted.maximum_order,
        'long_margin_ratio': f.long_margin_ratio,
        'candidate_margin_required': required_margin(proposed_fill, f, request.side) * quantity,
        'candidate_price': proposed_fill, 'movement_signal_to_attempt_mark_points': b.close - signal_bar.close,
        'adverse_open_slippage_points': ticks, 'entry_fee_at_candidate': entry_fee,
        'candidate_distance_risk_to_probe': distance_risk,
        'extra_slippage_reserved_by_account': reserve_slippage,
        'account_risk_reservation': total_reserved,
        'terminal_order': asdict(order),
        'cost_at_candidate_is_hypothetical_if_rejected': order.status == 'REJECTED',
    }


def _fills(chain, request, openings, minutes, obligations, fees_factor, ticks):
    left = 0
    gross = fees = slippage_cost = D(0)
    entry = chain['fills'][0]
    basis = D(entry['price'])
    verified = []
    for row in chain['fills']:
        when = datetime.fromisoformat(row['bar_end'])
        observed = minutes[when]
        bar, f = observed.execution.bar, observed.execution.facts
        action, quantity, price = row['action'], row['quantity'], D(row['price'])
        if action == 'OPEN':
            required_at = request.confirmed_at
            if left or quantity != request.quantity or price != openings['candidate_price']:
                raise ValueError('R6_OPEN_FILL_SIZE')
            left = quantity
            fee_kind = 'open'
            movement = D(0)
            confirmed = quantity
            p3 = None
        else:
            obligation = obligations[row['decision_id']]
            if (obligation.position_id != request.decision_id or action != obligation.action
                    or not 1 <= quantity <= left):
                raise ValueError('R6_EXIT_FILL_SIZE')
            required_at = obligation.confirmed_at
            confirmed = obligation.quantity
            p3 = first_reduction_quantity(left) if action == 'REDUCE' else None
            if p3 is not None and p3 != confirmed:
                raise ValueError('R6_ORDINARY_QUARTER_REGRESSION')
            left -= quantity
            fee_kind = 'close_today' if row['trading_day'] == entry['trading_day'] else 'close'
            movement = (price - basis) * f.multiplier * quantity
        shift = ticks * f.tick_size
        fee = f.fees.amount(fee_kind, price, f.multiplier) * fees_factor * quantity
        if (
            not when > max(required_at, observed.facts_known_at)
            or datetime.fromisoformat(row['fill_at']) != observed.received_at or not bar.low <= price <= bar.high
            or price != bar.close + (shift if action == 'OPEN' else -shift)
            or (row['bar_source'], row['fee_source'], row['execution_source']) != (
                bar.source_identity, f.fees.source_id, f.source_id,
            )
            or row['fee_kind'] != fee_kind or D(row['fee']) != fee or D(row['gross']) != movement
            or row['remaining_after_fill'] != left
        ):
            raise ValueError('R6_FILL_SOURCE_COST_OR_CLOCK')
        gross += movement
        fees += fee
        slip = shift * f.multiplier * quantity
        slippage_cost += slip
        verified.append({
            **_fill_clock(row), 'decision_confirmed_at': required_at, 'obligation_quantity': confirmed,
            'p3_ordinary_first_quarter_recheck': p3, 'execution_mark_close': bar.close,
            'slippage_points': shift, 'slippage_cost': slip,
        })
    if left or gross != D(chain['gross']) or fees != D(chain['fees']) or gross - fees != D(chain['net']):
        raise ValueError('R6_TRADE_CASH_RECONCILIATION')
    return verified, gross, fees, slippage_cost


def _price_path(times, minutes, first, last, stop):
    held = [minutes[when].execution.bar for when in times[bisect_right(times, first):bisect_right(times, last)]]
    touch = next((bar for bar in held if bar.low <= stop), None)
    close = next((bar for bar in held if bar.close <= stop), None)
    return {
        'first_low_at_or_below_probe': touch.bar_end if touch else None,
        'first_completed_close_at_or_below_probe': close.bar_end if close else None,
        'minimum_observed_close_while_held': min((b.close for b in held), default=None),
    }


def audit(*, source=INPUT):
    inputs = {name: _verified(source / name, sha) for name, sha in PINNED.items()}
    report, index = (json.loads(inputs[k]) for k in ('report.json', 'chains.json'))
    if (
        (report['since'], report['through']) != tuple(map(str, WINDOW)) or report['contract'] != 'JM2605'
        or report['mode'] != 'OPENED_TRAINING_REPLAY_ONLY' or report['original_blind_scoring'] is not False
        or report['automatic_price_stop'] is not False or report['interruption'] is not None
        or index['report_sha256'] != PINNED['report.json'] or index['account_tape_sha256'] != PINNED['account-tape.jsonl.gz']
        or index['model_sha256'] != report['model_sha256'] or _wire(trade_chains(report['fills'])) != index['trades']
    ):
        raise ValueError('R6_TRAINING_SCOPE')
    account, minutes, requests, obligations = replay(report, inputs['account-tape.jsonl.gz'])
    policy = account.policy
    probe = D(report['risk_budget_probe_points'])
    times = sorted(minutes)
    orders = defaultdict(list)
    for order in account.order_events:
        orders[order.decision_id].append(order)
    signal_ids = {row['simulation_only_intent_id'] for row in report['candidates'] if 'simulation_only_intent_id' in row}
    if set(requests) != signal_ids:
        raise ValueError('R6_SIMULATION_REQUEST_COVERAGE')
    openings, rejections = {}, []
    for key, request in requests.items():
        order = orders[key][-1]
        attempt = minutes.get(order.at)
        first_eligible = next(
            (when for when in times[bisect_right(times, request.confirmed_at):]
             if when > minutes[when].facts_known_at), None,
        )
        if (
            request.quantity != report['research_position_quantity'] or attempt is None
            or order.at != first_eligible or orders[key][0].status != 'PENDING'
            or order.status not in ('FILLED', 'REJECTED')
        ):
            raise ValueError('R6_TERMINAL_OPEN_EVIDENCE')
        record = _entry_attempt(request, minutes[request.confirmed_at], attempt, order, policy, probe)
        openings[key] = record
        if order.status == 'REJECTED':
            rejections.append(record)
    trades = []
    handovers = [(datetime.fromisoformat(r['bar_end']), r['handover'])
                 for r in report['holding_trace'] if r['status'] == 'HANDOVER']
    for chain in index['trades']:
        key = chain['open_intent_id']
        opening = openings[key]
        if opening['terminal_order']['status'] != 'FILLED':
            raise ValueError('R6_REJECTED_REQUEST_WITH_FILL')
        fills, gross, fees, slippage = _fills(
            chain, requests[key], opening, minutes, obligations, policy.fee_factor, policy.slippage_ticks,
        )
        first, last = (datetime.fromisoformat(fills[i]['bar_end']) for i in (0, -1))
        exit_unfilled = [
            asdict(order) for fill in fills[1:] for order in orders[fill['decision_id']] if order.status == 'UNFILLED'
        ]
        path = _price_path(times, minutes, first, last, requests[key].risk_stop)
        trades.append({
            'opening': opening, 'fills': fills, 'exit_unfilled_attempts': exit_unfilled,
            'positions_after_fills': [fill['remaining_after_fill'] for fill in fills],
            'holding_period_handover': [detail for when, detail in handovers if first < when < last],
            'price_path': path, 'gross_from_fill_prices': gross, 'fees': fees,
            'slippage_in_fill_prices_already': slippage, 'net': gross - fees,
            'net_loss_exceeds_research_opening_limit': -(gross - fees) > policy.trade_risk_limit,
        })
    if (
        (len(trades), len(rejections), len(account.fills)) != (9, 2, 22)
        or sum((t['net'] for t in trades), D(0)) != D(index['realized_net'])
        or len({r['opening']['decision_id'] for r in trades}) != len(trades)
    ):
        raise ValueError('R6_EPISODE_COVERAGE')
    return _wire({
        'mode': 'OPENED_HISTORICAL_SIMULATION_R6_AUDIT', 'window': WINDOW,
        'source_sha256': PINNED, 'course_and_owner_evidence': source_notes(),
        'research_policy': asdict(policy), 'model_sha256': report['model_sha256'],
        'account_projection_sha256': report['account_projection_sha256'],
        'actual_knowledge': 'COMPLETED_ENDPOINT_AND_DATED_EXECUTION_ARCHIVE_PROXY_ONLY',
        'model_availability': report['entry_simulation_clock'],
        'accepted_original_risk_budgets_for_nine_trades': 0, 'accepted_original_technical_stops_for_nine_trades': 0,
        'executable_general_original_default': False,
        'summary': {
            'opening_requests': len(openings), 'simulated_trades': len(trades), 'simulated_fills': len(account.fills),
            'opening_rejections': dict(Counter(o['terminal_order']['reason'] for o in rejections)),
            'exit_unfilled_attempts': dict(Counter(
                order['reason'] for t in trades for order in t['exit_unfilled_attempts']
            )),
            'fill_quantity_paths': dict(Counter('→'.join(map(str, t['positions_after_fills'])) for t in trades)),
            'fees': sum((t['fees'] for t in trades), D(0)),
            'slippage_in_fill_prices_already': sum((t['slippage_in_fill_prices_already'] for t in trades), D(0)),
            'net': sum((t['net'] for t in trades), D(0)),
            'probe_completed_close_episodes': sum(t['price_path']['first_completed_close_at_or_below_probe'] is not None for t in trades),
            'loss_exceeds_opening_limit_count': sum(t['net_loss_exceeds_research_opening_limit'] for t in trades),
        },
        'trades': trades, 'opening_rejections': rejections,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=OUTPUT / 'audit.json')
    args = parser.parse_args()
    report = audit()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write('\n')
    print(json.dumps(report['summary'], ensure_ascii=False))


if __name__ == '__main__':
    main()
