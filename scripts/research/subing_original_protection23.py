"""Apply P6 to the distinct given short entries used in the B23 comparisons."""
from collections import defaultdict
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal as D
import json

from app.market_data.research_inputs import _wire
from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, ResearchPolicy, SubmitOpenings
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_holding23 as holding
from scripts.research import subing_original_risk22 as sizing
from scripts.research import subing_original_risk23 as ledger

DT = datetime.fromisoformat
POLICY = ResearchPolicy(('jm',))
CONTRACT = holding.CONTRACT
PROBE = 'P6_GIVEN_SHORT_EXECUTION_COMPARISON_ONLY'


class _P6Probe(ledger.account.Account):
    """A single given entry sized by P6, with no separately supplied P1 monetary budget."""

    def __init__(self, request, plan):
        super().__init__('p6-only-' + request.decision_id, POLICY)
        self.given, self.plan = request, plan

    def _within_trade_budget(self, request, exposure):
        return (request == self.given and request.evidence_id == PROBE and request.protective_stop
                and request.contract == CONTRACT and request.side == 'SHORT'
                and self.plan.status == 'P6_RISK_ESTIMATED' and self.plan.target_loss > 0
                and request.risk_stop == self.plan.formula_price and request.quantity == self.plan.target_lots
                and exposure.is_finite() and exposure > 0)


def _origins(paths):
    groups = defaultdict(list)
    for key in ('box_cases', 'bottom_cases'):
        for case in paths[key]:
            plan = case['path']['plan']
            groups[plan['frequency'], DT(plan['entry_at'])].append(plan['identity'])
    for item in paths['handover'].values():
        for lane in ('base', 'if_independently_approved'):
            plan = item[lane]['plan']
            groups[plan['frequency'], DT(plan['entry_at'])].append(plan['identity'])
    return groups


def _estimate(minute, clock, row):
    bar = minute.execution.bar
    end, day, freq = bar.bar_end, bar.trading_day, clock.frequency
    if (not minute.active_rank1 or bar.physical_contract != CONTRACT or clock.trading_day != day
            or end not in clock.management_ends or row['trading_day'] != str(day)
            or bar.close != D(row['close']) or minute.facts_known_at > end or minute.received_at != end):
        raise ValueError('PROTECTION23_MARKET_CLOCK')
    start, finish = next((a, b) for a, b in clock.sessions if a < end <= b)
    if start != bar.session_open_at:
        raise ValueError('PROTECTION23_SESSION')
    session = SessionProof(day, start, finish, start, clock.session_source_sha256)
    average = sizing.rule.Average(CONTRACT, freq, day, end, end, D(str(row['ema'])),
                                  'FROZEN_TRAINING_' + freq + '_EMA21', 'EMA21')
    entry = sizing.capital.EntryPrice(CONTRACT, day, freq, 'SHORT', bar.close, end, bar.source_identity)
    execution = sizing.capital.ExecutionReceipt(minute.execution.facts, minute.facts_known_at, minute.minimum_order,
                                                minute.maximum_order, 'FROZEN_MINUTE_RESEARCH_ORDER_BOUNDS')
    slips = POLICY.slippage_ticks
    return sizing.rule.review_sizing(at=end, entry=entry, average=average, execution=execution,
                                     costs=sizing.capital.KnownCosts(slips, slips, end, 'OPENED_JM2605_RESEARCH'),
                                     completion=sizing.rule.Completion(CONTRACT, freq, end, end, session))


def replay():
    owner = sizing._answer_sources()
    paths = holding.replay()
    minutes, clocks, _, markets, hashes = holding.archive._archive()
    if paths['sources']['market_sha256'] != hashes:
        raise ValueError('PROTECTION23_ARCHIVE')
    index = {m.execution.bar.bar_end: i for i, m in enumerate(minutes)}
    results = []
    for (freq, end), ids in sorted(_origins(paths).items(), key=lambda pair: pair[0][1]):
        i = index[end]
        minute = minutes[i]
        bar = minute.execution.bar
        clock = clocks[bar.trading_day][freq]
        row = markets[freq][end]
        plan = _estimate(minute, clock, row)
        trace = dict(at=end, frequency=freq, references=ids, old_given_price=bar.close + D(10),
                     close=bar.close, ema=D(str(row['ema'])), p6=asdict(plan), fills=[], events=[], pending=None)
        results.append(trace)
        if plan.status != 'P6_RISK_ESTIMATED':
            continue
        # Reuse the *research* capital cap and execution rules, never convert it to an owner rule.
        identity = 'conditional-' + freq + end.isoformat()
        book = ledger.account.Account('fixed-' + identity, POLICY)
        book.apply(MinuteBatch((minute,)))
        confirm = end + holding.archive.bridge.TICK
        request = OpenRequest(identity, 'jm', CONTRACT, 'SHORT', plan.target_lots, confirm, plan.formula_price,
                              PROBE, protective_stop=True)
        book.apply(SubmitOpenings(confirm, (request,)))
        if book.fills:
            raise ValueError('PROTECTION23_SAME_BAR')
        for later in minutes[i + 1:]:
            if not book.pending_opens:
                break
            book.apply(MinuteBatch((later,)))
        if any(f.fill_at <= confirm or f.contract != CONTRACT for f in book.fills):
            raise ValueError('PROTECTION23_FILL_IDENTITY')
        if book.positions and book.positions[CONTRACT].protective_stop != plan.formula_price:
            raise ValueError('PROTECTION23_STOP_DRIFT')
        trace.update(fills=list(map(asdict, book.fills)), events=list(map(asdict, book.order_events)),
                     pending=bool(book.pending_opens))
        # Same command stream, independent ledger. P7, costs, slippage, margin and quote checks stay in force.
        other = _P6Probe(request, plan)
        restart = _P6Probe(request, plan)
        for command in book.tape:
            other.apply(command)
            restart.apply(ledger._command(ledger.record(command)))
            if ledger.projection(other) != ledger.projection(restart):
                raise ValueError('PROTECTION23_RESTORE_DRIFT')
        if (any(f.fill_at <= confirm or f.contract != CONTRACT for f in other.fills)
                or other.positions and other.positions[CONTRACT].protective_stop != plan.formula_price):
            raise ValueError('PROTECTION23_P6_EXECUTION')
        if other.fills:
            fill, = other.fills
            terms = minutes[index[fill.fill_at]].execution.facts
            # The legacy cap uses the executable open quote and one remaining tick,
            # not the pre-decision estimate of a full round trip.
            charged = ((request.risk_stop - fill.price + terms.tick_size * POLICY.slippage_ticks)
                       * terms.multiplier * fill.quantity + fill.fee)
            rejected = book.order_events[-1].reason == 'RESEARCH_PLANNED_RISK_LIMIT'
            if (not terms.limit_down <= request.risk_stop <= terms.limit_up
                    or rejected != (charged > POLICY.trade_risk_limit)):
                raise ValueError('PROTECTION23_EXECUTION_BUDGET')
            trace['fixed_budget_exposure'] = charged
        trace['p6_only'] = dict(fills=list(map(asdict, other.fills)), events=list(map(asdict, other.order_events)),
                                pending=bool(other.pending_opens), account_id=other.run_id)
    return _wire(dict(inputs=hashes, owner=owner['P6'], scope='GIVEN_SHORT_OPEN_ONLY', autonomous_entries=0,
                      independent_score=None, comparison_trade_budget=POLICY.trade_risk_limit, groups=results))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True))
