"""Admit previously confirmed Original opportunities to the research account."""

from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
from typing import Literal

from .subing_one_lot.portfolio import required_margin
from .subing_original.account import ExecutionMinute, OpenRequest, OriginalAccount, SubmitOpenings, _known_bounds
from .subing_original_feature_review_v2 import CrossChartFacts
from .subing_original_priority_v2 import Funding, HigherDirection, Opportunity, ReviewedOrder, evaluate_priority
from .subing_original_sizing import InitialRiskPlan, plan_position


POLICY = 'subing_original_shared_admission_v1'
COMPARISON_BASIS = 'SIGNED_INTERSECTION_OVER_CLOSE'
ZERO = Decimal(0)


@dataclass(frozen=True, slots=True)
class AdmissionOpportunity:
    """Caller supplies the period/discipline-confirmed request and its already known sizing evidence."""

    request: OpenRequest
    frame: CrossChartFacts
    plan: InitialRiskPlan | None
    higher: HigherDirection | None = None


@dataclass(frozen=True, slots=True)
class AdmissionDecision:
    request: OpenRequest
    status: Literal['ADMITTED', 'ALREADY_SUBMITTED', 'SKIP_INSUFFICIENT_FUNDS', 'REJECTED', 'WAIT_EVIDENCE']
    reason: str
    required_margin: Decimal | None = None
    planned_risk: Decimal | None = None
    opening_cost: Decimal | None = None
    comparison_evidence_id: str | None = None


@dataclass(frozen=True, slots=True)
class _Commitment:
    margin: Decimal
    risk: Decimal
    cost: Decimal

    def capital(self, account):
        return self.margin + self.cost * account.policy.margin_fraction


def _aware(value):
    return isinstance(value, datetime) and value.utcoffset() is not None


def _positive(value):
    return isinstance(value, Decimal) and value.is_finite() and value > 0


def _commitment(account, mark, request):
    bar, facts = mark.execution.bar, mark.execution.facts
    slip = facts.tick_size * account.policy.slippage_ticks
    direction = 1 if request.side == 'LONG' else -1
    quote = bar.close + direction * slip
    if not facts.limit_down <= quote <= facts.limit_up:
        return None
    commission = facts.fees.amount('open', quote, facts.multiplier) * account.policy.fee_factor
    cost = (commission + slip * facts.multiplier) * request.quantity
    risk = direction * (quote - request.risk_stop) * facts.multiplier * request.quantity + cost
    return _Commitment(required_margin(quote, facts, request.side) * request.quantity, risk, cost)


def _context_issue(account, item, as_of, mark):
    request, frame, plan = item.request, item.frame, item.plan
    if (request.confirmed_at != as_of or not _aware(frame.bar_end) or not _aware(frame.confirmed_at)
            or not frame.bar_end <= frame.confirmed_at <= as_of or frame.bar_end != account.last_at):
        return 'WAIT_EVIDENCE', 'SIGNAL_OR_ACCOUNT_CLOCK_UNPROVEN'
    if ((request.product, request.contract, request.side) != (frame.scope.product, frame.contract, frame.scope.side)
            or request.product not in account.policy.products or not request.decision_id.strip()
            or not request.evidence_id.strip()):
        return 'REJECTED', 'OPPORTUNITY_IDENTITY_CONFLICT'
    if (not frame.signal_source.strip() or not frame.previous_source.strip() or frame.signal_source == frame.previous_source
            or not _positive(frame.close)
            or not _positive(frame.volume_ratio)
            or frame.volume_relation != ('HIGHER' if frame.volume_ratio > 1 else 'LOWER' if frame.volume_ratio < 1
                                         else 'EQUAL')):
        return 'WAIT_EVIDENCE', 'CHART_PRICE_OR_VOLUME_UNPROVEN'
    if not isinstance(frame.height_points, Decimal) or not frame.height_points.is_finite():
        return 'WAIT_EVIDENCE', 'CHART_INTERSECTION_UNPROVEN'
    if account.rank1.get(request.product) not in (None, request.contract):
        return 'REJECTED', 'PHYSICAL_CONTRACT_NOT_RANK1'
    if (mark is None or not mark.active_rank1 or account.rank1.get(request.product) != request.contract
            or mark.received_at > as_of or mark.facts_known_at > as_of):
        return 'WAIT_EVIDENCE', 'CURRENT_EXECUTION_FACTS_UNPROVEN'
    bar, facts = mark.execution.bar, mark.execution.facts
    if (bar.bar_end != frame.bar_end or bar.trading_day != account.day
            or (bar.product, bar.physical_contract) != (request.product, request.contract)):
        return 'WAIT_EVIDENCE', 'CURRENT_EXECUTION_FACTS_UNPROVEN'
    if frame.scope.frequency in ('5m', '15m', '30m', '60m') and frame.close != bar.close:
        return 'REJECTED', 'INTRADAY_CHART_EXECUTION_CLOSE_CONFLICT'
    if plan is None or not _aware(plan.decision_at) or plan.decision_at != as_of:
        return 'WAIT_EVIDENCE', 'CURRENT_SIZING_PLAN_UNPROVEN'
    if ((plan.contract, plan.frequency, plan.side, plan.trading_day, plan.entry_reference, plan.multiplier, plan.stop.price)
            != (request.contract, frame.scope.frequency, request.side, bar.trading_day, frame.close, facts.multiplier,
                request.risk_stop)):
        return 'REJECTED', 'SIZING_IDENTITY_CONFLICT'
    try:
        expected = plan_position(contract=plan.contract, frequency=plan.frequency, side=plan.side,
                                 trading_day=plan.trading_day, decision_at=plan.decision_at,
                                 entry_reference=plan.entry_reference, multiplier=plan.multiplier,
                                 budget=plan.budget, stop=plan.stop)
    except ValueError:
        return 'WAIT_EVIDENCE', 'CURRENT_SIZING_PLAN_UNPROVEN'
    if plan != expected:
        return 'REJECTED', 'SIZING_IDENTITY_CONFLICT'
    if request.quantity > plan.nominal_size.quantity:
        return 'REJECTED', 'RESEARCH_SIZE_LIMIT'
    bounds = _known_bounds(mark, request.quantity)
    if bounds:
        return ('WAIT_EVIDENCE' if bounds == 'ORDER_BOUNDS_UNPROVEN' else 'REJECTED', bounds)
    return None


def _cash_capacity(account, as_of):
    if (account.last_received_at is None or account.last_received_at > as_of
            or account.last_command_at is not None and account.last_command_at > as_of or account.unproven_marks):
        return None
    equity = account.equity()
    capital = equity * account.policy.margin_fraction - account.margin()
    risk = equity - account.day_start + account.policy.day_loss_limit
    # Existing pending opens can still compete with this batch. Reserve from facts already known at this clock.
    for request in account.pending_opens.values():
        mark = account.marks.get(request.contract)
        if (mark is None or mark.execution.bar.trading_day != account.day or not mark.active_rank1
                or account.rank1.get(request.product) != request.contract or mark.received_at > as_of
                or _known_bounds(mark, request.quantity)):
            return None
        exposure = _commitment(account, mark, request)
        if exposure is None or exposure.risk <= exposure.cost:
            return None
        capital -= exposure.capital(account)
        risk -= exposure.risk
    return Funding(max(capital, ZERO), max(risk, ZERO), 'CNY', as_of, account.run_id)


def _reviewed_priority(opportunities, available, as_of, order):
    """Reuse higher-period priority and check P4's order against the supplied comparison evidence."""
    if (order is None or order.comparison_basis != COMPARISON_BASIS
            or len({(item.frame.scope.frequency, item.frame.scope.side) for item in opportunities}) != 1):
        return None
    distances = {}
    for item in opportunities:
        frame = item.frame
        if (not isinstance(frame.height_over_close, Decimal) or not frame.height_over_close.is_finite()
                or frame.height_over_close != frame.height_points / frame.close):
            return None
        distances[item.opportunity_id] = abs(frame.height_over_close)
    try:
        priority = evaluate_priority(opportunities, available, as_of=as_of, reviewed_order=order)
    except ValueError:
        return None
    for support in (True, False):
        peer_distances = [distances[row.opportunity_id] for row in priority if row.higher_support is support]
        if peer_distances != sorted(set(peer_distances)) or (support is False and len(peer_distances) > 1):
            return None
    if any(row.higher_support is None for row in priority):
        return None
    return priority


def evaluate_admission(
    account: OriginalAccount, opportunities: tuple[AdmissionOpportunity, ...], *, as_of: datetime,
    reviewed_order: ReviewedOrder | None = None,
) -> tuple[AdmissionDecision, ...]:
    """Evaluate projected commitments from the consumed minute. This function leaves the ledger untouched."""
    if not opportunities:
        return ()
    if not _aware(as_of):
        raise ValueError('ORIGINAL_ADMISSION_AWARE_CLOCK_REQUIRED')
    identities = [item.request.decision_id for item in opportunities]
    if len(set(identities)) != len(identities):
        raise ValueError('ORIGINAL_ADMISSION_DUPLICATE_IDENTITY')
    products = Counter(item.request.product for item in opportunities)
    occupied = {position.product for position in account.positions.values()} | {
        request.product for request in account.pending_opens.values()
    }
    occupied.update(account.marks[contract].execution.bar.product for contract in account.pending_exits
                    if contract in account.marks)
    recent_changes = {account.marks[event.contract].execution.bar.product for event in reversed(account.order_events)
                      if event.contract in account.marks and account.last_at is not None
                      and account.last_at <= event.at <= as_of and event.status in ('FILLED', 'PARTIAL', 'CANCELLED', 'REJECTED')}
    prior_events = {event.decision_id: event for event in account.order_events if event.decision_id in identities}
    taken = {request.decision_id: request for command in account.tape if isinstance(command, SubmitOpenings)
             for request in command.requests if request.decision_id in prior_events}
    reviewed = []
    ready = {}
    uncertain_peer = False
    for item in sorted(opportunities, key=lambda item: item.request.decision_id):
        request = item.request
        mark = account.marks.get(request.contract)
        if request.decision_id in prior_events:
            event = prior_events[request.decision_id]
            issue = (('ALREADY_SUBMITTED', event.reason) if taken.get(request.decision_id) == request
                     else ('REJECTED', 'ORDER_IDENTITY_CONFLICT'))
        elif products[request.product] > 1:
            issue = ('WAIT_EVIDENCE', 'SAME_PRODUCT_OPPORTUNITY_CONFLICT')
        elif request.product in occupied:
            issue = ('REJECTED', 'SAME_PRODUCT_POSITION_OR_PENDING_ORDER')
        elif request.product in recent_changes:
            issue = ('REJECTED', 'ACCOUNT_EVENT_AT_SIGNAL_CLOCK')
        elif account.day_halted:
            issue = ('REJECTED', 'RESEARCH_DAY_LOSS_LIMIT')
        else:
            issue = _context_issue(account, item, as_of, mark)
            uncertain_peer |= issue is not None and issue[0] == 'WAIT_EVIDENCE'
        if issue is not None:
            reviewed.append(AdmissionDecision(request, *issue))
            continue
        assert isinstance(mark, ExecutionMinute)
        exposure = _commitment(account, mark, request)
        if exposure is None:
            reviewed.append(AdmissionDecision(request, 'WAIT_EVIDENCE', 'INDICATIVE_QUOTE_UNPROVEN'))
            uncertain_peer = True
        elif exposure.risk <= exposure.cost or exposure.risk > account.policy.trade_risk_limit:
            reviewed.append(AdmissionDecision(request, 'REJECTED', 'RESEARCH_PLANNED_RISK_LIMIT',
                                              exposure.margin, exposure.risk, exposure.cost))
        else:
            ready[request.decision_id] = (item, exposure)
    if not ready:
        return tuple(reviewed)
    available = _cash_capacity(account, as_of)
    if uncertain_peer or available is None:
        reason = 'PEER_ELIGIBILITY_UNPROVEN' if uncertain_peer else 'ACCOUNT_CAPACITY_UNPROVEN'
        return tuple(reviewed + [AdmissionDecision(item.request, 'WAIT_EVIDENCE', reason) for item, _ in ready.values()])

    if len(ready) == 1:
        order = tuple(ready)
        evidence = None
    else:
        peers = tuple(Opportunity(key, item.frame, item.higher,
                                  Funding(exposure.capital(account), exposure.risk, 'CNY', as_of, item.request.evidence_id))
                      for key, (item, exposure) in ready.items())
        if (reviewed_order is not None and len(set(reviewed_order.opportunity_ids)) == len(reviewed_order.opportunity_ids)
                and set(ready) <= set(reviewed_order.opportunity_ids) <= set(identities)):
            reviewed_order = replace(reviewed_order, opportunity_ids=tuple(
                key for key in reviewed_order.opportunity_ids if key in ready))
        priority = _reviewed_priority(peers, available, as_of, reviewed_order)
        if priority is None:
            return tuple(reviewed + [AdmissionDecision(item.request, 'WAIT_EVIDENCE', 'PEER_COMPARABILITY_OR_ORDER_UNPROVEN')
                                     for item, _ in ready.values()])
        assert reviewed_order is not None
        order = tuple(row.opportunity_id for row in priority)
        evidence = reviewed_order.source_identity

    capital, risk = available.capital, available.risk
    for identity in order:
        item, exposure = ready[identity]
        needed = exposure.capital(account)
        if needed > capital:
            status, reason = 'SKIP_INSUFFICIENT_FUNDS', 'SHARED_MARGIN_LIMIT'
        elif exposure.risk > risk:
            status, reason = 'SKIP_INSUFFICIENT_FUNDS', 'SHARED_RISK_LIMIT'
        else:
            status, reason = 'ADMITTED', 'OPEN_ORDER_PENDING_AFTER_SIGNAL'
            capital -= needed
            risk -= exposure.risk
        reviewed.append(AdmissionDecision(item.request, status, reason, exposure.margin, exposure.risk, exposure.cost,
                                          evidence))
    return tuple(reviewed)


def submit_admissions(
    account: OriginalAccount, opportunities: tuple[AdmissionOpportunity, ...], *, as_of: datetime,
    reviewed_order: ReviewedOrder | None = None,
) -> tuple[AdmissionDecision, ...]:
    """Queue each admitted original request in proven priority order. Normal account fills remain strictly later."""
    decisions = evaluate_admission(account, opportunities, as_of=as_of, reviewed_order=reviewed_order)
    for decision in decisions:
        if decision.status == 'ADMITTED':
            account.apply(SubmitOpenings(as_of, (decision.request,)))
    return decisions
