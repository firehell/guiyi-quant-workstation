"""Compare A22 entry screens and P6/P7 on the opened JM2605 journal prefix."""

from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path

from app.backtest_center.codec import digest
from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_capital16 as capital
from guiyi_quant import subing_original_learned_entry as learned
from guiyi_quant import subing_original_risk22 as risk
from scripts.research import subing_original_entry22 as entry
from scripts.research import subing_original_risk17 as old
from scripts.research import subing_original_risk22 as calibration


POLICY = 'subing_original_combined22_historical_decision_comparison_v1'
P6_REPORT_SHA = '782484be21b09ed767dd08f86c13c9794a579389177c2a98a69d9eb6b6eaf7f0'


def _classification(old_status, screen, risk_view, sizing):
    if screen['status'] == 'DO_NOT_OPEN':
        return 'BLOCKED_BY_NEW_ENTRY_SCREEN'
    if risk_view.daily in ('ACCOUNT_CLEAR_REQUIRED', 'DAILY_NEW_OPEN_BLOCKED') or risk_view.product == 'PRODUCT_PAUSED':
        return 'BLOCKED_BY_P7_ON_OLD_ACCOUNT_PREFIX'
    if old_status != 'OPEN':
        return 'OLD_SIGNAL_DID_NOT_AUTHORIZE_OPEN'
    if (sizing.status != 'P6_RISK_ESTIMATED'
            or any(reason.endswith(('_UNCONFIRMED', '_UNPROVEN')) for reason in screen['reasons'])):
        return 'MISSING_NEW_SCREEN_OR_SIZING_EVIDENCE'
    return 'COMPATIBLE_NECESSARY_CONDITIONS_ONLY'


def _matching_p6(sizing, frozen):
    current = asdict(sizing)
    return current.keys() == frozen.keys() and all(
        val == Decimal(frozen[key]) if isinstance(val, Decimal) else val == frozen[key]
        for key, val in current.items())


class PrefixReplay(old.Replay):
    def __init__(self, report, facts, old_rows, known_p6):
        super().__init__(report)
        self.facts, self.old_rows, self.known_p6 = facts, old_rows, known_p6
        self.p7 = risk.State(self.account.run_id, calibration.SOURCE)
        self.session_day_starts = {}
        self.receipts = []
        self.pre_submit = None
        self.comparisons = []

    def _risk_frame(self, at):
        account = self.account
        day = account.day
        equity = account.valuation()['equity']
        opening = tuple(sorted((request.decision_id, contract) for contract, request in account.pending_opens.items()))
        exiting = tuple(sorted((request.intent_id, contract) for contract, request in account.pending_exits.items()))
        positions = tuple(sorted((c, p.side, p.quantity) for c, p in account.positions.items()))
        day_start = self.session_day_starts.setdefault(day, risk.DayStartEquity(
            account.run_id, day, account.day_start, at, 'PRE_FIRST_MARK_OPENED_ARCHIVE_DAY_START'))
        return risk.Frame(account.run_id, calibration.SOURCE, at, day, positions, opening, exiting,
                          equity - account.cash if equity is not None else None, account.day_start, equity,
                          day_start, tuple(self.receipts), True)

    def _candidate(self, request, at):
        candidate = super()._candidate(request, at)
        self.pre_submit = self._risk_frame(at)
        return candidate

    def _round_receipts(self, fills):
        receipts = super()._round_receipts(fills)
        self.receipts.extend(receipts)
        return receipts

    def _decision(self, at, frame):
        old_row = self.old_rows[at]
        facts, upper, prefix, detail = self.facts[at]
        account = self.account
        minute = account.marks['JM2605']
        bar = minute.execution.bar
        if ((facts.cross.contract, facts.cross.bar_end, facts.cross.close, facts.trading_day)
                != ('JM2605', at, bar.close, frame.day.isoformat())
                or minute.received_at != at or bar.bar_end != at
                or sum(q for _, _, q in frame.positions) != old_row['quantity_before']
                or bool(self.pre_submit) != ('simulation_only_intent_id' in old_row)):
            raise ValueError('COMBINED22_SAME_CLOCK_PREFIX_IDENTITY')
        prior_only = tuple(point.bar.bar_end for point in upper)
        if any(end >= at for end in prior_only):
            raise ValueError('COMBINED22_UPPER_NOT_STRICTLY_PRIOR')
        screen = entry._checks(facts, upper, {'actual': facts.actual_volume})['actual']
        if screen['counterfactual'] or screen['intent'] is not None:
            raise ValueError('COMBINED22_ENTRY_SCREEN_MODE')
        session, = [s for s in self.windows[frame.day] if s.start < at <= s.end]
        completion = risk.Completion('JM2605', '15m', at, at, session)
        opportunity = risk.Opportunity('JM2605', frame.day, at, at, prefix, False, completion)
        _, risk_view = risk.advance(self.p7, replace(frame, opportunity=opportunity))
        quote = capital.EntryPrice('JM2605', frame.day, '15m', 'LONG', bar.close, at, bar.source_identity)
        if facts.cross.close_minus_ema21 is None:
            raise ValueError('COMBINED22_LOCAL_EMA_UNPROVEN')
        average = risk.Average('JM2605', '15m', frame.day, at, facts.cross.confirmed_at,
                               bar.close - facts.cross.close_minus_ema21, facts.cross.signal_source, 'EMA21')
        execution = capital.ExecutionReceipt(minute.execution.facts, minute.facts_known_at, minute.minimum_order,
                                             minute.maximum_order, 'FROZEN_MINUTE_RESEARCH_ORDER_BOUNDS')
        ticks = account.policy.slippage_ticks
        costs = capital.KnownCosts(ticks, ticks, at, 'FROZEN_TRAINING_SLIPPAGE_COMPARISON')
        sizing = risk.review_sizing(at=at, entry=quote, average=average, completion=completion,
                                    execution=execution, costs=costs)
        approval = _wire(asdict(sizing))
        identity = old_row.get('simulation_only_intent_id')
        p6 = self.known_p6.get(identity)
        if identity and (p6 is None or not _matching_p6(sizing, p6['research_design'])):
            raise ValueError('COMBINED22_FIXED_P6_REPLAY_DRIFT')
        status = old_row['signal']['status']
        outcome = _classification(status, screen, risk_view, sizing)
        return dict(at=at, day=frame.day, contract=bar.physical_contract, prefix_sha256=prefix,
                    prior_market=detail['strict_prior'], co_completed_excluded=detail['co_completed_excluded'],
                    old_status=status, old_applied=old_row['applied'], old_reasons=old_row['signal']['reasons'],
                    old_request_id=identity, daily_loss_limit=frame.limit.equity / 20,
                    previous_account=dict(positions=frame.positions, pending_opens=frame.pending_opens,
                                          pending_exits=frame.pending_exits, closed_rounds_now=[r.round_id for r in self.receipts]),
                    p7={**asdict(risk_view), 'stopped_products_before': self.p7.halted_products,
                        'funding_assumption': None}, p6=approval, a22=screen, classification=outcome,
                    independently_qualified=False, new_intent=None)

    def step(self, at, group):
        self.receipts.clear()
        self.pre_submit = None
        super().step(at, group)
        after = self._risk_frame(at)
        if at in self.facts:
            self.comparisons.append(self._decision(at, self.pre_submit if self.pre_submit is not None else after))
        self.p7, _ = risk.advance(self.p7, after)


def replay():
    report, _, commands = old._loads()
    selected = {datetime.fromisoformat(row['bar_end']): row for row in report['candidates']}
    if len(selected) != 35 or sum('simulation_only_intent_id' in r for r in selected.values()) != 11:
        raise ValueError('COMBINED22_OLD_DECISION_SCOPE')
    model, _, _, _, hashes, _, _ = entry.clock.data('training')
    facts, market = entry._sample('training', selected.keys())
    if facts.keys() != selected.keys() or hashes != market['market_sha256']:
        raise ValueError('COMBINED22_MARKET_SCOPE')
    for at, row in selected.items():
        forecast = learned.evaluate_learned_entry(model, facts[at][0], as_of=at)
        if _wire(asdict(forecast)) != row['signal']:
            raise ValueError('COMBINED22_OLD_FORECAST_DRIFT')
    p6 = json.loads(old.sizing._verified(calibration.OUT, P6_REPORT_SHA))
    known_p6 = {row['prior_journal_id']: row for row in p6['history']['sizing']}
    if set(known_p6) != {r['simulation_only_intent_id'] for r in selected.values() if 'simulation_only_intent_id' in r}:
        raise ValueError('COMBINED22_P6_REPORT_SCOPE')
    run = PrefixReplay(report, facts, selected, known_p6)
    run.drive(groupby(commands, old._at))
    final = old.journal.projection(run.account)
    if (final != report['final'] or digest(final) != report['account_projection_sha256']
            or tuple(row['at'] for row in run.comparisons) != tuple(sorted(selected))
            or len(run.account.fills) != 22):
        raise ValueError('COMBINED22_REPLAY_SCOPE')
    rows = run.comparisons
    requests = [row for row in rows if row['old_request_id'] is not None]
    new_sources = dict(a22_receipt=entry.rules.ANSWER_SHA256, a16_clarification=entry._clarification(),
                       p6_p7_receipts={key: row['receipt_sha256'] for key, row in p6['owner'].items()})
    return _wire(dict(policy=POLICY, input_hashes=hashes, training_sources=old.sizing.PINNED,
                      a22_policy=entry.rules.POLICY, risk22_policy=risk.POLICY, p6_report_sha256=P6_REPORT_SHA,
                      answer_sources=new_sources,
                      code_sha256={Path(path).name: sha256(Path(path).read_bytes()).hexdigest()
                                   for path in (__file__, entry.__file__, entry.rules.__file__, risk.__file__)},
                      window=(report['since'], report['through']), original_account_projection_sha256=digest(final),
                      total=Counter(r['classification'] for r in rows),
                      old_requests=Counter(r['classification'] for r in requests), rows=rows,
                      new_intents=[], new_fills=[], additional_budget_or_funding_assumptions=[], independent_score=None))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, allow_nan=False, indent=2))
