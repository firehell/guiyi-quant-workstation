"""Adaptive shared-capital sizing and admission preflight, with no production side effects."""
from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from statistics import median

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.subing_one_lot import planned_loss
from guiyi_quant.subing_original.account import OpenRequest, _known_bounds
from guiyi_quant.subing_original_admission import AdmissionOpportunity, evaluate_admission
from guiyi_quant.subing_original_priority_v2 import Funding, Opportunity, _higher_support
from guiyi_quant.subing_original_sizing import RiskBudget, plan_position
from scripts.research import subing_adaptive_coverage44 as coverage
from scripts.research import subing_adaptive_evaluation as evaluation

ROOT = coverage.ROOT
PLAN = '70f282d25bc08d574ef3225c1c1b24321b54cbdac46073a22b978aa0d08a29b5'
MARKET15 = 'aa94ab474e1d4d54024a0b321dcfc46d7cfb273bfd0ee07a37cbc50a2c90dfec'
VOLATILITY_PROBE = 'a54cb46771edf080bd0ab11c9bcc713753e779b6694c62fe92af661e42ef26d8'
METHODS = ('fixed_minimum_times_four', 'fixed_risk', 'volatility_scaled_risk')
D = Decimal


@dataclass(frozen=True)
class VolatilityEvidence:
    contract: str
    frequency: str
    known_at: datetime
    current_normalized_atr: Decimal
    historical_normalized_atr: Decimal
    source: str


@dataclass(frozen=True)
class CorrelationReview:
    pair: tuple[str, str]
    through: datetime
    known_at: datetime
    same_date_return_source: str
    policy_source: str
    allowed: bool


@dataclass(frozen=True)
class Sized:
    admission: AdmissionOpportunity | None
    reason: str
    planned_quantity: int | None = None
    per_lot_risk: Decimal | None = None
    budget: Decimal | None = None
    evidence: str | None = None


@dataclass(frozen=True)
class PriorFundingRejection:
    opportunity_source: str
    decision_id: str
    rejected_at: datetime


def _positive(value):
    return isinstance(value, Decimal) and value.is_finite() and value > 0


def _aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def _volatility_budget(volatility, frame, budget):
    if (volatility is None or (volatility.contract, volatility.frequency) != (frame.contract, frame.scope.frequency)
            or not _aware(volatility.known_at) or volatility.known_at >= frame.bar_end
            or not volatility.source.strip() or not _positive(volatility.current_normalized_atr)
            or not _positive(volatility.historical_normalized_atr)):
        return None
    return budget * min(D(1), volatility.historical_normalized_atr / volatility.current_normalized_atr)


def _quantity(method, min_qty, budget, risk):
    return min_qty * 4 if method == METHODS[0] else int(budget // risk)


def size(account, minute, frame, stop, *, method, eligible, entry_evidence, higher=None, volatility=None):
    """Build one fully costed fixed request from the current eligible signal and physical mark."""
    if method not in METHODS:
        raise ValueError('PORTFOLIO44_SIZING_METHOD')
    if eligible is False:
        return Sized(None, 'ENTRY_INELIGIBLE')
    if eligible is not True or not entry_evidence or not frame.signal_source or not frame.previous_source:
        return Sized(None, 'ENTRY_EVIDENCE_REQUIRED')
    bar, facts = minute.execution.bar, minute.execution.facts
    decision = frame.confirmed_at
    if (not _aware(decision) or not _aware(frame.bar_end)
            or (frame.contract, frame.scope.product, frame.bar_end) != (bar.physical_contract, bar.product, bar.bar_end)
            or (bar.session_close_at != frame.bar_end if frame.scope.frequency == '1d' else frame.close != bar.close)
            or not bar.bar_end <= minute.received_at <= decision or minute.facts_known_at > decision
            or not minute.active_rank1 or account.rank1.get(bar.product) != frame.contract
            or account.last_at != frame.bar_end or account.marks.get(frame.contract) != minute
            or bar.trading_day != account.day):
        return Sized(None, 'CURRENT_RANK1_OR_CLOCK_UNPROVEN')
    if minute.minimum_order is None or minute.maximum_order is None:
        return Sized(None, 'ORDER_BOUNDS_UNPROVEN')
    if stop is None:
        return Sized(None, 'TECHNICAL_STOP_REQUIRED')
    budget = account.policy.trade_risk_limit
    if method == METHODS[2]:
        budget = _volatility_budget(volatility, frame, budget)
        if budget is None:
            return Sized(None, 'STRICT_PRIOR_VOLATILITY_REQUIRED')
    risk_budget = RiskBudget(budget, bar.trading_day, decision, payload_hash((account.run_id, asdict(account.policy), method)))
    try:
        plan = plan_position(contract=frame.contract, frequency=frame.scope.frequency, side=frame.scope.side,
                             trading_day=bar.trading_day, decision_at=decision, entry_reference=frame.close,
                             multiplier=facts.multiplier, budget=risk_budget, stop=stop)
    except ValueError:
        return Sized(None, 'TECHNICAL_STOP_OR_BUDGET_UNPROVEN', budget=budget)
    direction = D(1) if frame.scope.side == 'LONG' else -D(1)
    slip = facts.tick_size * account.policy.slippage_ticks
    entry = bar.close + direction * slip
    reference_loss = planned_loss(entry, stop.price, frame.scope.side, facts, account.policy.slippage_ticks)
    if reference_loss is None or not facts.limit_down <= entry <= facts.limit_up:
        return Sized(None, 'INDICATIVE_PRICE_OR_RISK_UNPROVEN', budget=budget)
    price_risk = (abs(entry - stop.price) + slip) * facts.multiplier
    risk = price_risk + (reference_loss - price_risk) * account.policy.fee_factor
    quantity = _quantity(method, minute.minimum_order, budget, risk)
    if method != METHODS[0]:
        quantity = min(quantity, plan.nominal_size.quantity)
    evidence = payload_hash((method, entry_evidence, asdict(plan), facts.source_id, facts.fees.source_id,
                             asdict(volatility) if method == METHODS[2] else None))
    if bounds := _known_bounds(minute, quantity):
        return Sized(None, bounds, quantity, risk, budget, evidence)
    if risk * quantity > budget or quantity > plan.nominal_size.quantity:
        return Sized(None, 'COSTED_TRADE_RISK_LIMIT', quantity, risk, budget, evidence)
    request = OpenRequest(f'{account.run_id}:P44:{evidence}', frame.scope.product, frame.contract, frame.scope.side,
                          quantity, decision, stop.price, evidence, True)
    return Sized(AdmissionOpportunity(request, frame, plan, higher), 'COSTED_PLAN_READY', quantity, risk, budget, evidence)


def _pair_reviews(reviews, products, as_of):
    pairs = {(a, b) for i, a in enumerate(products) for b in products[i + 1:]}
    seen = {}
    for review in reviews:
        if review.pair not in pairs:
            continue
        if (review.pair in seen or not _aware(review.through)
                or not _aware(review.known_at) or not review.through <= review.known_at < as_of
                or not review.same_date_return_source or not review.policy_source or type(review.allowed) is not bool):
            return 'CORRELATION_REVIEW_UNPROVEN'
        seen[review.pair] = review.allowed
    if seen.keys() != pairs:
        return 'CORRELATION_REVIEW_UNPROVEN'
    return 'CORRELATION_EXPOSURE_DECLINED' if not all(seen.values()) else None


def allocate(account, plans, *, as_of, reviewed_order=None, correlations=(), previously_rejected=()):
    """Use the Original admission contract on verified inputs and leave the ledger untouched."""
    if not _aware(as_of):
        raise ValueError('PORTFOLIO44_ALLOCATION_CLOCK')
    plans = tuple(plans)
    ready = tuple(plan.admission for plan in plans if plan.admission is not None)
    if not ready:
        return dict(status='NO_QUALIFIED_PLAN', decisions=())
    if any(plan.admission is None and plan.reason not in (
            'ENTRY_INELIGIBLE', 'ORDER_VOLUME_OUT_OF_BOUNDS', 'COSTED_TRADE_RISK_LIMIT') for plan in plans):
        return dict(status='PEER_ELIGIBILITY_UNPROVEN', decisions=())
    if any(not _aware(prior.rejected_at) or prior.rejected_at > as_of for prior in previously_rejected):
        return dict(status='REJECTED_PLAN_CLOCK_UNPROVEN', decisions=())
    if any(item.request.decision_id == prior.decision_id or item.frame.signal_source == prior.opportunity_source
           and item.request.confirmed_at <= prior.rejected_at for item in ready for prior in previously_rejected):
        return dict(status='NEW_PLAN_AFTER_INSUFFICIENT_FUNDS_REQUIRED', decisions=())
    if len(ready) > 1:
        zero = Funding(D(0), D(0), 'CNY', as_of, account.run_id)
        if any(_higher_support(Opportunity(item.request.decision_id, item.frame, item.higher, zero)) is not True
               for item in ready):
            return dict(status='P4_HIGHER_DIRECTION_UNPROVEN', decisions=())
    current = {position.product for position in account.positions.values()}
    current.update(request.product for request in account.pending_opens.values())
    decisions = evaluate_admission(account, ready, as_of=as_of, reviewed_order=reviewed_order)
    products = sorted(current | {item.request.product for item in decisions if item.status == 'ADMITTED'})
    if reason := _pair_reviews(correlations, products, as_of):
        return dict(status=reason, decisions=())
    return dict(status='EVALUATED', decisions=decisions)


def preflight(m15=None):
    protocol, marker, _ = (ROOT / 'docs/research/subing-adaptive-portfolio44.md').read_bytes().partition(
        '\n## 结果\n'.encode())
    if not marker or sha256(protocol).hexdigest() != PLAN:
        raise ValueError('PORTFOLIO44_PROTOCOL')
    if m15 is not None and payload_hash(m15) != MARKET15:
        raise ValueError('PORTFOLIO44_15M_EVIDENCE_IDENTITY')
    inventory = coverage.collect(m15=m15)
    control = evaluation.third_window()
    available = {}
    for key, window in inventory['windows'].items():
        rows = window['products']
        available[key] = dict(span=window['span'], products=len(rows), coverage_sources=window['sources'],
                              pricing_verified={f: sum(row['pricing'][f]['status'] == 'VERIFIED' for row in rows)
                                                for f in coverage.FREQUENCIES},
                              physical_minutes=sum(r['physical_minutes'] for r in rows),
                              order_bound_gaps={r['product']: r['order_upper_days_unproven']
                                                for r in rows if r['order_upper_days_unproven']},
                              outgoing_gaps={r['product']: r['outgoing_gaps'] for r in rows if r['outgoing_gaps']})
    return dict(status='BLOCKED_ADAPTIVE_SHARED_INPUTS', protocol=PLAN, methods={m: 'NOT_RUN' for m in METHODS},
                windows=available, market_15m=MARKET15 if m15 is not None else None,
                single_product_control=dict(source=evaluation.THIRD, contract='JM2605',
                                                              physical_input=evaluation.PHYSICAL,
                                                              verified_crosses=len(control['signals'])),
                missing=['PORTFOLIO_ADAPTIVE_ENTRY_TAPE', 'COMPARABLE_SIMULTANEOUS_OPPORTUNITY_WITNESSES',
                         'PORTFOLIO_VOLATILITY_REFERENCE_TAPE', 'APPROVED_CORRELATION_POLICY_AND_RETURN_TAPE',
                         'PORTFOLIO_EXIT_AND_RESTART_PARITY'],
                independent_score=None)


def lc_market_order_evidence():
    """Supplement only the 2023 LC2401 rank1 segment. Keep the old generic column untouched."""
    from app.backtest_center import plus_costs

    contract = 'LC2401'
    catalog, shared, _, _ = coverage._source(ROOT, '2023')
    product, = [r for r in catalog['products'] if r['product'] == 'lc']
    period, = [r for r in product['frequencies']['30m'] if r['contract'] == contract]
    segment, = [r for r in shared['minute_evidence']['lc'] if r['contract'] == contract and r['rank1']]
    _, digest, version = plus_costs._reviewed_terms(contract, True)
    bundle = coverage._checked(plus_costs.reviewed_cost_path(contract, minimum_order_size=True), digest)
    order = bundle['evidence']['gfex_market_order_quantity']
    daily = bundle['evidence']['gfex_daily_opening_limit']
    if daily['physical_contract'] != contract or (period['selected_since'], period['selected_through']) != (
            segment['since'], segment['through']):
        raise ValueError('LC44_SCOPE')
    result = {}
    for row in bundle['rows']:
        day = row['trading_date']
        if not segment['since'] <= day <= segment['through']:
            continue
        if row['contract'] != contract or day in result:
            raise ValueError('LC44_IDENTITY')
        lower, _, upper = plus_costs._minimum_order_bounds(row, order, contract, date.fromisoformat(day))
        facts = daily['trading_days'][day]
        cap = facts['gross_daily_client_open_cap']
        generic = row['max_order_quantity']
        if (facts['maximum_market_lots'] != upper or facts['minimum_open_lots'] != lower
                or (cap is None) != (day < daily['first_cap_trading_date'])
                or (cap is not None and (type(cap) is not int or cap <= 0))
                or (generic is not None and D(generic) < upper)):
            raise ValueError('LC44_QUANTITY')
        result[day] = dict(minimum_open=lower, maximum_per_market_order=upper,
                           daily_opening_cap=cap, original_generic=generic)
    supplement = [d for d, r in result.items() if r['original_generic'] is None]
    if (payload_hash(list(result)) != period['trading_days_sha256']
            or supplement != segment['order_upper_days_unproven']):
        raise ValueError('LC44_CALENDAR')
    return dict(source=digest, version=version, contract=contract, market_only=True,
                supplemented_days=len(supplement), rows=result)


def prior_volatility(rows, frame, source):
    """Compute the frozen 81-line ATR20 and preceding 60-value median for the known JM signal."""
    clock = tuple(datetime.fromisoformat(row['bar_end']) for row in rows)
    if not source or any(not _aware(at) for at in clock) or any(a >= b for a, b in zip(clock, clock[1:])):
        raise ValueError('PORTFOLIO44_VOLATILITY_PREFIX_CLOCK')
    tick = timedelta(microseconds=1)
    preceding = [(at, row) for at, row in zip(clock, rows, strict=True) if at + tick < frame.bar_end][-81:]
    if len(preceding) != 81:
        return None
    close = [D(row['close']) for _, row in preceding]
    high = [D(row['high']) for _, row in preceding]
    low = [D(row['low']) for _, row in preceding]
    if any(not (_positive(p) and _positive(lo) and _positive(hi) and lo <= p <= hi)
           for p, lo, hi in zip(close, low, high, strict=True)):
        raise ValueError('PORTFOLIO44_VOLATILITY_PRICE')
    true_range = [max(high[i] - low[i], abs(high[i] - close[i-1]), abs(low[i] - close[i-1]))
                  for i in range(1, len(preceding))]
    values = [sum(true_range[i-20:i], D(0)) / (20 * close[i]) for i in range(20, len(preceding))]
    identity = payload_hash((VOLATILITY_PROBE, source, [row for _, row in preceding]))
    return VolatilityEvidence(frame.contract, frame.scope.frequency, preceding[-1][0] + tick,
                              values[-1], median(values[:-1]), identity)


def probe_jm(*, with_volatility=False):
    """Compare sizing at the first bound JM order's actual pre-order snapshot without submitting it."""
    from guiyi_quant.subing_original.account import SubmitOpenings
    from guiyi_quant.subing_original_feature_review_v2 import ChartScope, CrossChartFacts
    from guiyi_quant.subing_original_sizing import TechnicalStop
    from scripts.research import subing_adaptive_window40 as window

    if with_volatility:
        raw = (ROOT / 'docs/research/subing-adaptive-portfolio44.md').read_bytes()
        _, _, tail = raw.partition('\n## 单信号波动补证约定\n'.encode())
        registered, marker, _ = tail.partition('\n## 单信号波动补证结果\n'.encode())
        if not marker or sha256(registered).hexdigest() != VOLATILITY_PROBE:
            raise ValueError('PORTFOLIO44_VOLATILITY_PROTOCOL')
    bundle = evaluation.third_window()
    frozen = window.load('inputs', bundle['input_sha256'])
    prepared, gate, signals = window.prepare(frozen, bundle['input_sha256'])
    fields = ('at', 'side', 'action', 'range_reason', 'source', 'last_reference')
    actions = tuple({key: item[key] for key in fields} for item in signals)
    if payload_hash(actions) != bundle['run']['action_sha256']:
        raise ValueError('PORTFOLIO44_PROBE_ACTION_IDENTITY')
    book = window.timed._Timed(prepared, gate, actions, 'timed').drive().account
    commands, ledger = book.tape, window.timed.joint.ledger
    index, request = next((i, item.requests[0]) for i, item in enumerate(commands) if isinstance(item, SubmitOpenings))
    snapshot = ledger.restore(book.run_id, book.policy, [ledger.record(c) for c in commands[:index]], calendar=book.calendar)
    archived = next(row for row in bundle['run']['candidates'] if row.get('request_id') == request.decision_id)
    inputs = window.followup.entries._market_inputs(gate.work, frozen['frames'], window.START, gate.data[-1])
    market = next(facts.market for facts, _ in inputs if facts.market.confirmed_at == request.confirmed_at)
    ratio = market.volume / market.previous_volume if market.previous_volume > 0 else None
    relation = 'UNKNOWN' if ratio is None else 'HIGHER' if ratio > 1 else 'LOWER' if ratio < 1 else 'EQUAL'
    frame = CrossChartFacts(ChartScope(market.product, market.frequency, request.side), market.contract,
                            market.bar_end, market.confirmed_at, market.source, market.previous_source,
                            market.height, market.close, market.height / market.close, ratio, relation,
                            market.close - market.local_ema)
    stop = TechnicalStop(request.contract, market.frequency, request.side, request.risk_stop, market.bar_end,
                         request.confirmed_at, request.evidence_id)
    volatility = (prior_volatility(frozen['frames']['15m'], frame, gate.data[-1]['15m.json'])
                  if with_volatility else None)
    return dict(action_at=market.bar_end, known_at=market.confirmed_at, contract=request.contract, stop=stop.price,
                source=bundle['input_sha256'], request_id=request.decision_id, original=archived['action'],
                volatility=asdict(volatility) if volatility else None,
                methods={method: asdict(size(snapshot, snapshot.marks[market.contract], frame, stop, method=method,
                                             eligible=True, entry_evidence=request.evidence_id,
                                             volatility=volatility)) for method in METHODS})


if __name__ == '__main__':
    from argparse import ArgumentParser

    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--jm-probe', action='store_true')
    parser.add_argument('--volatility-probe', action='store_true')
    parser.add_argument('--coverage-15m', type=Path)
    parser.add_argument('--lc-market-bounds', action='store_true')
    options = parser.parse_args()
    m15 = json.loads(options.coverage_15m.read_bytes())['coverage_15m'] if options.coverage_15m else None
    result = preflight(m15)
    if options.lc_market_bounds:
        result['supplementary_market_bounds'] = lc_market_order_evidence()
    if options.jm_probe or options.volatility_probe:
        result['single_signal_sizing_probe'] = probe_jm(with_volatility=options.volatility_probe)
    print(json.dumps(_wire(result), ensure_ascii=False, sort_keys=True, indent=2))
