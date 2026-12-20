"""Reviewed Original research sizing and simultaneous-opportunity allocation."""

from dataclasses import dataclass, fields, replace
from datetime import datetime
from decimal import Decimal

from .subing_original.decision import DecisionFrame, DecisionState, FillReceipt
from .subing_original_jm_research_v3 import HoldingProgress, _obligation, _signals
from .subing_original_jm_research_v4 import JmResearchV4State
from .subing_original_jm_research_v4 import advance_jm_research as advance_v4
from .subing_original_jm_research_v4 import apply_jm_research_fill as apply_fill_v4
from .subing_original_position_v2 import StopRiskSize, size_from_stop_risk
from .subing_original_priority_v2 import Funding, Opportunity, ReviewedOrder, _funding_known, evaluate_priority


POLICY = "subing_original_position_review_03_v3"
FIRST_REDUCTION_EVIDENCE = "OWNER_ORIGINAL_REVIEW_03:P3"
PRIORITY_EVIDENCE = "OWNER_ORIGINAL_REVIEW_03:P4"
REPLAN_EVIDENCE = "OWNER_ORIGINAL_REVIEW_03:P5"


def first_reduction_quantity(position_quantity: int) -> int:
    """Floor the nominal quarter; zero means record the trigger without an order."""
    if type(position_quantity) is not int or position_quantity <= 0:
        raise ValueError("ORIGINAL_REDUCTION_QUANTITY_INVALID")
    return position_quantity // 4


@dataclass(frozen=True)
class FirstReductionObservation:
    position_id: str
    contract: str
    bar_end: datetime
    confirmed_at: datetime
    quantity_before: int
    proposed_quantity: int
    reasons: tuple[str, ...]
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class PositionDecisionState(JmResearchV4State):
    first_reduction_observation: FirstReductionObservation | None = None


def _with_position_state(state: JmResearchV4State) -> PositionDecisionState:
    return state if isinstance(state, PositionDecisionState) else PositionDecisionState(**{
        field.name: getattr(state, field.name) for field in fields(JmResearchV4State)
    })


def advance_jm_research(state: DecisionState, frame: DecisionFrame, **options):
    """Apply P3 only to a v4-confirmed first reduction with unresolved rounding."""
    result = advance_v4(state, frame, **options)
    decision = result.decision
    observed = _with_position_state(decision.state)
    decision = replace(decision, state=observed)
    if not (
        decision.status == "WAIT_EVIDENCE" and decision.reasons == ("FIRST_REDUCTION_ROUNDING_UNCONFIRMED",)
        and state.exit_state is not None and state.exit_state.pending is None and not state.exit_state.reduced_once
    ):
        return replace(result, decision=decision)
    if observed.first_reduction_observation is not None:
        decision = replace(decision, status="HOLD", reasons=("FIRST_REDUCTION_ALREADY_RECORDED",))
        return replace(result, decision=decision)

    before = getattr(state, "holding_progress", HoldingProgress())
    signal_state = replace(observed, holding_progress=replace(
        observed.holding_progress, consumed_structure_ids=before.consumed_structure_ids,
        prior_low_sequence_proven=before.prior_low_sequence_proven,
    ))
    previous_close = before.last_close if before.last_close is not None else options.get("previous_close")
    _, reduction_signals, _, _ = _signals(signal_state, state.exit_state, frame.exit, previous_close)
    if not reduction_signals:
        raise ValueError("ORIGINAL_REVIEW03_FIRST_REDUCTION_EVIDENCE")
    bar = frame.exit
    quantity = first_reduction_quantity(state.quantity)
    reasons = tuple(reason for reason, _ in reduction_signals)
    evidence = tuple(dict.fromkeys((POLICY, FIRST_REDUCTION_EVIDENCE, *(mark for _, ids in reduction_signals for mark in ids))))
    first = FirstReductionObservation(
        state.exit_state.position_id, state.contract, bar.bar_end, bar.confirmed_at, state.quantity, quantity, reasons, evidence,
    )
    observed = replace(observed, first_reduction_observation=first)
    if quantity == 0:
        return replace(result, decision=replace(
            decision, state=observed, status="HOLD", reasons=("FIRST_REDUCTION_RECORDED_WITHOUT_WHOLE_LOT",),
        ))

    intent = _obligation(observed, bar, "REDUCE", quantity, reduction_signals)
    intent = replace(intent, intent_id=f"{first.position_id}:{POLICY}:REDUCE:{bar.bar_end.isoformat()}", evidence_ids=evidence)
    broken = bar.previous_low is not None and bar.close < bar.previous_low
    restarted = bar.frequency == "15m" and broken
    technical = replace(observed.exit_state, pending=intent)
    if any(reason.endswith("FIRST_PREVIOUS_LOW") for reason in reasons):
        technical = replace(technical, first_break_at=bar.bar_end, intervening_bars=0)
    progress = replace(
        observed.holding_progress, qualified_run=0, handover_blocked=not restarted,
        restarted_15m=before.restarted_15m or restarted, prior_low_sequence_proven=before.prior_low_sequence_proven,
    )
    observed = replace(observed, exit_state=technical, holding_progress=progress)
    return replace(result, decision=replace(decision, state=observed, status="EXIT_INTENT", reasons=reasons, exit=intent))


def apply_jm_research_fill(state: DecisionState, fill: FillReceipt) -> PositionDecisionState:
    updated = _with_position_state(apply_fill_v4(state, fill))
    return replace(updated, first_reduction_observation=None) if fill.action == "OPEN" or not updated.quantity else updated


@dataclass(frozen=True, slots=True)
class SizedOpportunity:
    opportunity: Opportunity
    sizing_plan_id: str
    sizing_confirmed_at: datetime
    entry_eligible: bool | None
    entry_evidence_id: str
    entry_confirmed_at: datetime
    # P4/P5 give fixed funding commitments, without supplying physical quantities.
    planned_quantity: int | None = None


@dataclass(frozen=True, slots=True)
class ComparableIntersectionScale:
    sizing_plan_ids: tuple[str, ...]
    known_at: datetime
    source_identity: str
    measurement: str = "SIGNED_INTERSECTION_OVER_CLOSE"


@dataclass(frozen=True, slots=True)
class FundingDecision:
    opportunity_id: str
    sizing_plan_id: str
    planned_quantity: int | None
    required_capital: Decimal
    required_risk: Decimal
    status: str
    reason: str
    compared_at: datetime
    replan_after: datetime | None = None
    comparison_evidence_id: str | None = None
    rejected_plan_ids: frozenset[str] = frozenset()


def _has_entry_facts(plan, as_of):
    frame = plan.opportunity.frame
    return (
        bool(plan.entry_evidence_id.strip()) and plan.entry_confirmed_at.utcoffset() is not None
        and frame.confirmed_at <= plan.entry_confirmed_at <= as_of and frame.bar_end.utcoffset() is not None
        and frame.bar_end <= frame.confirmed_at and bool(frame.signal_source.strip()) and bool(frame.previous_source.strip())
    )


def _distance(plan):
    frame = plan.opportunity.frame
    raw, close, ratio, volume = frame.height_points, frame.close, frame.height_over_close, frame.volume_ratio
    if (not all(isinstance(value, Decimal) and value.is_finite() for value in (raw, close, ratio, volume))
            or close <= 0 or volume <= 0 or ratio != raw / close
            or frame.volume_relation != ("HIGHER" if volume > 1 else "LOWER" if volume < 1 else "EQUAL")):
        return None
    return abs(ratio)


def _peer_order(plans, scale, as_of, legacy):
    signal_at = plans[0].opportunity.frame.confirmed_at
    if (
        scale is None or len(plans) < 2 or scale.known_at.utcoffset() is None or not signal_at <= scale.known_at <= as_of
        or not scale.source_identity.strip() or scale.measurement != "SIGNED_INTERSECTION_OVER_CLOSE"
        or len(scale.sizing_plan_ids) != len(plans)
        or set(scale.sizing_plan_ids) != {plan.sizing_plan_id for plan in plans}
        or len({(plan.opportunity.frame.scope.side, plan.opportunity.frame.scope.frequency) for plan in plans}) != 1
        or not all(item.higher_support is True and item.reason != "HIGHER_OR_FUNDING_FACTS_UNPROVEN" for item in legacy)
    ):
        return None
    distances = tuple(_distance(plan) for plan in plans)
    if any(distance is None for distance in distances) or len(set(distances)) != len(plans):
        return None
    ordered = tuple(plan.opportunity.opportunity_id for _, plan in sorted(zip(distances, plans, strict=True), key=lambda row: row[0]))
    return ReviewedOrder(ordered, scale.known_at, scale.source_identity, PRIORITY_EVIDENCE)


def evaluate_funding(
    plans: tuple[SizedOpportunity, ...], available: Funding, *, as_of: datetime,
    scale: ComparableIntersectionScale | None = None, previous: tuple[FundingDecision, ...] = (),
) -> tuple[FundingDecision, ...]:
    """Rank certified comparable peers and check their original plans against shared funding."""
    if not plans:
        return ()
    # Validate a simultaneous batch before filtering out ineligible or deferred plans.
    evaluate_priority(tuple(plan.opportunity for plan in plans), available, as_of=as_of)
    prior = {item.opportunity_id: item for item in previous}
    if (len(prior) != len(previous) or len({plan.sizing_plan_id for plan in plans}) != len(plans)
            or any(not plan.sizing_plan_id.strip() or plan.sizing_confirmed_at.utcoffset() is None
                   or plan.planned_quantity is not None and (type(plan.planned_quantity) is not int or plan.planned_quantity <= 0)
                   or plan.entry_eligible is not None and type(plan.entry_eligible) is not bool for plan in plans)
            or any(item.compared_at.utcoffset() is None or item.compared_at > as_of
                   or item.replan_after is not None and item.replan_after.utcoffset() is None for item in previous)):
        raise ValueError("ORIGINAL_REVIEW03_FUNDING_PLAN_IDENTITY")

    def record(plan, status, reason, *, evidence=None):
        required = plan.opportunity.required
        old = prior.get(plan.opportunity.opportunity_id)
        rejected = old.rejected_plan_ids if old is not None else frozenset()
        replan_after = old.replan_after if old is not None else None
        if replan_after is not None:
            rejected = rejected or frozenset((old.sizing_plan_id,))
        if status == "SKIP_INSUFFICIENT_FUNDS":
            rejected = rejected | {plan.sizing_plan_id}
            replan_after = as_of
        return FundingDecision(
            plan.opportunity.opportunity_id, plan.sizing_plan_id, plan.planned_quantity, required.capital, required.risk,
            status, reason, as_of, replan_after, evidence, rejected,
        )

    active, separate = [], []
    missing_eligibility = False
    for plan in plans:
        old = prior.get(plan.opportunity.opportunity_id)
        verified = (_has_entry_facts(plan, as_of) and plan.entry_eligible is not None
                    and plan.sizing_confirmed_at <= as_of
                    and _funding_known(plan.opportunity.required, currency=available.currency, as_of=as_of))
        rejected = old.rejected_plan_ids if old is not None else frozenset()
        if old is not None and old.replan_after is not None:
            rejected = rejected or frozenset((old.sizing_plan_id,))
        if old is not None and (plan.sizing_plan_id in rejected or old.replan_after is not None and (
            plan.sizing_confirmed_at <= old.replan_after or not verified or plan.entry_eligible is not True
        )):
            separate.append(record(plan, "WAIT_EVIDENCE", "RESIZING_REQUIRES_NEW_CONFIRMED_PLAN",
                                   evidence=REPLAN_EVIDENCE))
        elif not verified:
            missing_eligibility = True
            separate.append(record(plan, "WAIT_EVIDENCE", "ENTRY_OR_SIZING_FACTS_UNPROVEN"))
        elif not plan.entry_eligible:
            separate.append(record(plan, "SKIP_ENTRY_INELIGIBLE", "ENTRY_GATE_NOT_SATISFIED"))
        else:
            active.append(plan)
    if missing_eligibility:
        return tuple(separate + [record(plan, "WAIT_EVIDENCE", "PEER_ELIGIBILITY_UNPROVEN") for plan in active])
    if not active:
        return tuple(separate)

    opportunities = tuple(plan.opportunity for plan in active)
    legacy = evaluate_priority(opportunities, available, as_of=as_of)
    order = _peer_order(active, scale, as_of, legacy)
    allocated = evaluate_priority(opportunities, available, as_of=as_of, reviewed_order=order) if order else legacy
    by_id = {plan.opportunity.opportunity_id: plan for plan in active}
    return tuple(record(
        by_id[item.opportunity_id], item.status, item.reason,
        evidence=order.source_identity if order else None,
    ) for item in allocated) + tuple(separate)


__all__ = [
    "POLICY", "StopRiskSize", "size_from_stop_risk", "first_reduction_quantity", "advance_jm_research",
    "apply_jm_research_fill", "ComparableIntersectionScale", "SizedOpportunity", "FundingDecision", "evaluate_funding",
]
