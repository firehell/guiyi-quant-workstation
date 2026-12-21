"""Replay P6/P7 evidence against the previously opened, fixed JM2605 journal."""

from dataclasses import asdict, replace
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256
from itertools import groupby
from pathlib import Path

from app.backtest_center.codec import digest
from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_capital16 as capital
from guiyi_quant import subing_original_risk22 as rule
from scripts.research import subing_original_owner18 as owner
from scripts.research import subing_original_risk17 as opened
from scripts.research import subing_original_training_chain as charts
from scripts.research.subing_original_batch6 import encoded, publish


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'output/subing-original-evidence-22/risk/report-v3.json'
PREVIOUS_REPORT = '4ac806ba01cbc61a88725c5a8d3d09560b80045dffd121b8c1fc85b09fc3ed59'
SUPPLEMENT = '067e76eb4f9fa9d51b848cc24d6b184e7a7cdff269ae8bb2255fe1f7a07b6a1e'
SUPPLEMENT_3 = '3. 是的，浮亏达到总仓位的5%就全清，按照整笔记录'
CLARIFICATION = '44cff6dea2d889ab52dcfddb57a8bd2aa1e0bf4c2fd5899ca5e3eabcd4431705'
CLARIFICATION_TEXT = '浮亏到 5 万，只看未平仓浮亏，这两点都对'
SOURCE = 'FROZEN_JM2605_FOUR_LOT_JOURNAL'
COMPARISON_BUDGET = D('5000')
P6 = '以均线价格增加15作为保护，不需要缓冲，单笔就按照最低手数*4就行，计入手续费和滑点'
P7 = '浮亏，全部清仓，连续损失3笔这个品种暂停，跨交易日行情继续出现机会就可以恢复'


def _answer_sources():
    answers = owner._archive()
    result = {}
    for key, expected in (('P6', P6), ('P7', P7)):
        if key not in answers:
            raise ValueError(f'RISK22_{key}_NOT_REGISTERED')
        text, receipt = answers[key]
        if text.rstrip('。').strip() != expected:
            raise ValueError(f'RISK22_{key}_SOURCE_DRIFT')
        result[key] = dict(response=text, receipt_sha256=receipt.digest, recorded_at=receipt.recorded_at)
    revision = opened.sizing._verified(ROOT / 'output/subing-original-owner-review' / (SUPPLEMENT + '.txt'),
                                       SUPPLEMENT).decode()
    if revision.splitlines().count(SUPPLEMENT_3) != 1:
        raise ValueError('RISK22_SUPPLEMENT_3_DRIFT')
    result['supplement_3'] = dict(response=SUPPLEMENT_3, receipt_sha256=SUPPLEMENT)
    clarification = opened.sizing._verified(ROOT / 'output/subing-original-owner-review' /
                                            (CLARIFICATION + '.txt'), CLARIFICATION).decode()
    if clarification.strip() != CLARIFICATION_TEXT:
        raise ValueError('RISK22_CLARIFICATION_DRIFT')
    result['clarification'] = dict(response=CLARIFICATION_TEXT, receipt_sha256=CLARIFICATION)
    return result


class Replay(opened.Replay):
    def __init__(self, report, rows):
        super().__init__(report)
        self.rows = {charts.end(row): row for row in rows['15m']}
        self.sizing = {}
        self.original = rule.State(self.account.run_id, SOURCE)
        self.counter = {basis: rule.State(self.account.run_id, SOURCE, basis) for basis in (rule.GROSS, rule.NET)}
        self.daily = {basis: rule.State(self.account.run_id, SOURCE) for basis in (rule.FLOATING, rule.EQUITY)}
        self.round_thresholds, self.daily_thresholds = {}, {}
        self.confirmed_days, self.confirmed_daily_triggers = {}, []
        self.confirmed_streak_trigger = None
        self.minima = {}
        self.receipts = []

    def _candidate(self, request, at):
        candidate = super()._candidate(request, at)
        row = self.rows[at]
        entry, execution = candidate.entry, candidate.execution
        if (entry.trading_day.isoformat() != row['trading_day'] or entry.price != D(row['close'])
                or entry.frequency != '15m'):
            raise ValueError('RISK22_AVERAGE_AND_REFERENCE_DRIFT')
        average = rule.Average(entry.contract, entry.frequency, entry.trading_day, at, at,
                               D(str(row['ema'])), 'FROZEN_TRAINING_15M_EMA21', 'EMA21')
        session, = [s for s in self.windows[entry.trading_day] if s.start < at <= s.end]
        completion = rule.Completion(entry.contract, entry.frequency, at, at, session)
        slips = self.account.policy.slippage_ticks
        costs = capital.KnownCosts(slips, slips, at, 'FROZEN_TRAINING_SLIPPAGE_COMPARISON')
        self.sizing[request.decision_id] = dict(
            at=at, contract=entry.contract, side=entry.side, average=average.price, price=entry.price,
            execution_minimum=execution.minimum_order, execution_maximum=execution.maximum_order,
            actual_requested=request.quantity, opening_period=average.frequency,
            fee_source=execution.facts.source_id, entry_exit_ticks=(slips, slips),
            research_design=asdict(rule.review_sizing(at=at, entry=entry, average=average, completion=completion,
                                                    execution=execution, costs=costs)),
        )
        return candidate

    def _round_receipts(self, new_fills):
        receipts = super()._round_receipts(new_fills)
        self.receipts.extend(receipts)
        return receipts

    def step(self, at, group):
        self.receipts.clear()
        super().step(at, group)
        account, day = self.account, self.account.day
        valuation = account.valuation()
        equity = valuation['equity']
        floating = equity - account.cash if equity is not None else None
        positions = tuple(sorted((c, p.side, p.quantity) for c, p in account.positions.items()))
        opening = tuple(sorted((r.decision_id, c) for c, r in account.pending_opens.items()))
        exiting = tuple(sorted((r.intent_id, c) for c, r in account.pending_exits.items()))
        frame = rule.Frame(account.run_id, SOURCE, at, day, positions, opening, exiting, floating,
                           account.day_start, equity, closed_rounds=tuple(self.receipts), rounds_complete=True)
        start = self.confirmed_days.setdefault(day, rule.DayStartEquity(
            account.run_id, day, account.day_start, at, 'PRE_FIRST_MARK_OPENED_ARCHIVE_DAY_START'))
        previous = self.original
        self.original, result = rule.advance(previous, replace(frame, limit=start))
        if self.original.daily_halt == day and previous.daily_halt != day:
            self.confirmed_daily_triggers.append(dict(day=day, at=at, loss=result.daily_loss,
                                                      clear_positions=result.clear_positions))
        if self.original.halted_products and not previous.halted_products:
            self.confirmed_streak_trigger = dict(day=day, at=at, products=self.original.halted_products,
                                                  fill_ids=tuple(fill for row in self.receipts for fill in row.fill_ids))
        if equity is not None:
            marks = self.minima.setdefault(day, dict(equity_delta=equity-account.day_start, floating=floating))
            marks['equity_delta'] = min(marks['equity_delta'], equity-account.day_start)
            marks['floating'] = min(marks['floating'], floating)
        for basis, previous in self.counter.items():
            state, _ = rule.advance(previous, frame)
            self.counter[basis] = state
            if state.halted_products and not previous.halted_products:
                self.round_thresholds[basis] = dict(at=at, day=day, products=state.halted_products,
                                                    rounds=[asdict(row) for row in self.receipts], positions=positions)
        for basis, previous in self.daily.items():
            limit = rule.DailyLimit(account.run_id, day, COMPARISON_BUDGET, basis,
                                   at - timedelta(microseconds=1), 'NOV08_ONE_LOT_AMOUNT_COMPARISON_ONLY')
            comparison = replace(frame, limit=limit)
            state, view = rule.advance(previous, comparison)
            self.daily[basis] = state
            if state.daily_halt == day and previous.daily_halt != day:
                if day not in self.daily_thresholds.setdefault(basis, {}):
                    self.daily_thresholds[basis][day] = dict(
                        at=at, day=day, equity_delta=equity-account.day_start, mark_to_market=floating,
                        loss=view.daily_loss, position_clearance=view.clear_positions, pending_open_ids=view.pending_open_ids,
                        source=account.marks['JM2605'].execution.bar.source_identity)


def _replay_history():
    report, chains, commands = opened._loads()
    _, rows, _, hashes = charts.load_inputs()
    run = Replay(report, rows)
    run.drive(groupby(commands, opened._at))
    final = opened.journal.projection(run.account)
    if (final != report['final'] or digest(final) != report['account_projection_sha256']
            or (run.minutes, len(run.sizing), len(run.rounds), len(run.account.fills)) != (14715, 11, 9, 22)
            or {r['round_id'] for r in run.rounds} != {r['open_intent_id'] for r in chains['trades']}
            or run.account.positions or run.account.pending_opens or run.account.pending_exits):
        raise ValueError('RISK22_JOURNAL_COVERAGE_OR_PROJECTION')
    sizing = [row | {'prior_journal_id': key, 'prior_order_result': run.requests[key]['terminal']}
              for key, row in run.sizing.items()]
    round_receipts = [{'at': r['closed_at'], 'trading_day': r['trading_day'], 'round_id': r['round_id'],
                       'gross': r['gross'], 'fees': r['fees'], 'net': r['net'], 'fills': r['fill_ids']} for r in run.rounds]
    confirmed_daily = {day: dict(start_equity=start.equity, threshold=start.equity / 20,
                                 minimum_floating=run.minima[day]['floating'], known_at=start.known_at)
                       for day, start in run.confirmed_days.items()}
    return dict(source=SOURCE, sources=opened.sizing.PINNED | {'15m.json': hashes['15m.json']}, sizing=sizing,
                minutes=run.minutes, fills=len(run.account.fills), closed_rounds=round_receipts,
                diagnostic_minima=run.minima, diagnostic_day_amount=COMPARISON_BUDGET,
                diagnostic_daily=run.daily_thresholds, diagnostic_third_loss=run.round_thresholds,
                floating_loss_percent='5', confirmed_daily=confirmed_daily,
                confirmed_daily_triggers=run.confirmed_daily_triggers, confirmed_streak_trigger=run.confirmed_streak_trigger,
                independently_qualified_recovery_count=0, account_projection_sha256=digest(final),
                official_daily_denominator='DAY_START_EQUITY', approved_protection_period='OPENING_PERIOD',
                official_round_fee_basis=rule.NET)


def replay():
    answers = _answer_sources()
    opened.sizing._verified(OUT.with_name('report.json'), PREVIOUS_REPORT)
    return _wire(dict(policy=rule.POLICY, rules_sha256=sha256(Path(rule.__file__).read_bytes()).hexdigest(),
                      owner=answers, previous_report_sha256=PREVIOUS_REPORT, history=_replay_history(),
                      generated_orders=[], independent_score=None))


if __name__ == '__main__':
    raw = encoded(replay())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    if not OUT.exists():
        publish(OUT, raw)
    if OUT.read_bytes() != raw:
        raise ValueError('RISK22_REPORT_DRIFT')
    print(sha256(raw).hexdigest(), OUT)
