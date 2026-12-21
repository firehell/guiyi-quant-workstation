"""Offline decision entry for the supported SuBing Original JM long path."""

from dataclasses import dataclass, replace
from datetime import datetime
from decimal import Decimal
import re

from .subing_original.decision import DecisionFrame, DecisionState, DecisionStep, FillReceipt, advance, apply_fill
from .subing_original.entry import ORIGINAL_REVIEWED, DailyBackground, EntryIntent
from .subing_original.exits import ExitObligation, ExitObservation, ExitState, JM_15M_LONG_EXIT_V2
from .subing_original.holding import JM_LONG_15M_HANDOVER
from .subing_original_entry_v4 import JmLongEntryDecision, NearZeroReview, VolumeScenario, evaluate_jm_15m_long


JM_HANDED_30M_EMA21 = "OWNER_ORIGINAL_20261212_JM_LONG_HANDED_30M_EMA21_V1"
JM_HANDED_30M_EXIT_V2 = "subing_original_jm_handed_30m_exit_v2"
JM_HANDED_30M_FIRST_PREVIOUS_LOW = "OWNER_ORIGINAL_20261212_JM_LONG_HANDED_30M_FIRST_PREVIOUS_LOW_V1"
_PREVIOUS_LOW_UNCONFIRMED = "PREVIOUS_LOW_ACTION_FOR_BASIS_UNCONFIRMED"


@dataclass(frozen=True)
class RecordedOpening:
    """A sealed actual-volume human opening used for a separate conditional replay."""

    decision_id: str
    signal_source_identity: str
    answer_sha256: str
    reviewed_at: datetime


@dataclass(frozen=True)
class JmResearchStep:
    decision: DecisionStep
    entry: JmLongEntryDecision | None = None
    opening_answer_sha256: str | None = None


def _apply_30m_exit_v2(before: ExitState, decision: DecisionStep, bar: ExitObservation) -> DecisionStep:
    """Use the evidence for the first 30m previous-low reduction on its verified position premise."""
    current = decision.state.exit_state
    if current.last_bar_end != bar.bar_end:
        return decision
    current = replace(
        current, episode_evidence_id=JM_HANDED_30M_EXIT_V2,
        consecutive_observations=current.consecutive_observations and (
            before.last_bar_end is None or before.episode_evidence_id == JM_HANDED_30M_EXIT_V2
        ),
    )
    decision = replace(decision, state=replace(decision.state, exit_state=current))
    if decision.status == "EXIT_INTENT":
        exit_intent = replace(
            decision.exit, intent_id=f"{before.position_id}:{JM_HANDED_30M_EXIT_V2}:{decision.exit.action}:{bar.bar_end.isoformat()}",
            evidence_ids=(JM_HANDED_30M_EXIT_V2, *decision.exit.evidence_ids),
        )
        return replace(decision, state=replace(decision.state, exit_state=replace(current, pending=exit_intent)),
                       exit=exit_intent)
    if current.pending is not None:
        return decision

    broken = bar.previous_low is not None and bar.close < bar.previous_low
    only_previous_low = decision.reasons == (_PREVIOUS_LOW_UNCONFIRMED,)
    if (
        broken and bar.ema21 is not None and bar.close > bar.ema21 and only_previous_low
        and decision.state.quantity == 4 and not before.reduced_once and before.first_break_at is None
        and current.consecutive_observations
    ):
        reasons = ("JM_HANDED_30M_FIRST_PREVIOUS_LOW",)
        obligation = ExitObligation(
            f"{before.position_id}:{JM_HANDED_30M_EXIT_V2}:REDUCE:{bar.bar_end.isoformat()}",
            before.position_id, before.contract, "REDUCE", 1, 1, bar.confirmed_at, reasons,
            (JM_HANDED_30M_EXIT_V2, JM_HANDED_30M_FIRST_PREVIOUS_LOW, JM_LONG_15M_HANDOVER),
        )
        updated = replace(current, first_break_at=bar.bar_end, pending=obligation)
        return replace(decision, state=replace(decision.state, exit_state=updated),
                       status="EXIT_INTENT", reasons=reasons, exit=obligation)

    if bar.previous_low is None or bar.ema21 is None or (broken and not before.reduced_once):
        # An unevaluated or conflicting break does not establish another first-break opportunity.
        current = replace(current, consecutive_observations=False)
        decision = replace(decision, state=replace(decision.state, exit_state=current))
    if only_previous_low:
        if before.reduced_once or before.first_break_at is not None:
            return replace(decision, reasons=("JM_HANDED_30M_SUBSEQUENT_PREVIOUS_LOW_UNCONFIRMED",))
        return replace(decision, reasons=("JM_HANDED_30M_FIRST_PREVIOUS_LOW_UNPROVEN",))
    if bar.previous_low is None:
        reasons = decision.reasons if decision.status == "WAIT_EVIDENCE" else ()
        return replace(decision, status="WAIT_EVIDENCE", reasons=reasons + ("ACTIVE_30M_PREVIOUS_LOW_MISSING",))
    return decision


def advance_jm_research(
    state: DecisionState,
    frame: DecisionFrame,
    *,
    prior_local_ema21: Decimal | None = None,
    daily_context: tuple[DailyBackground, ...] = (),
    near_zero: NearZeroReview | None = None,
    volume_scenario: VolumeScenario = "ACTUAL",
    use_inner_support_assumption: bool = False,
    recorded_opening: RecordedOpening | None = None,
    holding_policy: str | None = None,
) -> JmResearchStep:
    """Advance a completed decision frame. An order intent never changes position quantity."""
    if (
        holding_policy not in (None, JM_HANDED_30M_EXIT_V2)
        or (holding_policy is None and state.exit_state is not None
            and state.exit_state.episode_evidence_id == JM_HANDED_30M_EXIT_V2)
        or state.product != "jm" or frame.approval is not None or frame.entry_policy != ORIGINAL_REVIEWED
        or state.exit_state is not None and (
            state.exit_state.side, state.period.entry_frequency, state.exit_state.rule_version,
        ) != ("LONG", "15m", JM_15M_LONG_EXIT_V2)
        or state.period is not None and (
            state.period.active_frequency not in ("15m", "30m")
            or state.period.active_frequency == "30m" and state.period.handover_evidence_id != JM_LONG_15M_HANDOVER
        )
    ):
        raise ValueError("JM_RESEARCH_DECISION_SCOPE")
    if recorded_opening is not None and (
        frame.entry is None or state.quantity or state.pending_entry is not None or volume_scenario != "ACTUAL"
    ):
        raise ValueError("JM_RESEARCH_RECORDED_OPENING_SCOPE")

    observation = frame.exit
    if observation is not None and (observation.ema_close_evidence_id or observation.case_reduce_evidence_id):
        raise ValueError("JM_RESEARCH_EXTERNAL_EXIT_EVIDENCE")
    active_30m = (
        observation is not None and observation.frequency == "30m" and state.period is not None
        and state.period.active_frequency == "30m" and observation.bar_end > state.period.active_since
        and (state.exit_state.last_bar_end is None or observation.bar_end > state.exit_state.last_bar_end)
    )
    if active_30m:
        last = state.exit_state.last_bar_end
        previous = observation.previous_bar_end
        if (previous is None or (previous != last if last is not None else previous > state.period.active_since)):
            raise ValueError("JM_RESEARCH_30M_SEQUENCE_UNPROVEN")
        frame = replace(frame, exit=replace(observation, ema_close_evidence_id=JM_HANDED_30M_EMA21))

    opening = frame.entry
    if opening is not None and (
        (opening.product, opening.contract, opening.frequency) != ("jm", state.contract, "15m")
        or opening.confirmed_at != frame.at
    ):
        raise ValueError("JM_RESEARCH_ENTRY_FRAME_IDENTITY")
    decision = advance(state, replace(frame, entry=None))
    if active_30m and observation.ema21 is None and decision.exit is None:
        reasons = decision.reasons if decision.status == "WAIT_EVIDENCE" else ()
        decision = replace(decision, status="WAIT_EVIDENCE", reasons=reasons + ("ACTIVE_30M_EMA21_MISSING",))
    if active_30m and holding_policy == JM_HANDED_30M_EXIT_V2:
        decision = _apply_30m_exit_v2(state.exit_state, decision, observation)
    if opening is None or state.quantity or state.pending_entry is not None:
        return JmResearchStep(decision)

    entry = evaluate_jm_15m_long(
        opening, prior_local_ema21=prior_local_ema21, daily_context=daily_context,
        near_zero=near_zero, volume_scenario=volume_scenario,
        use_inner_support_assumption=use_inner_support_assumption,
    )
    if recorded_opening is None:
        return JmResearchStep(
            replace(decision, state=replace(decision.state, pending_entry=entry.intent),
                    status=entry.status, reasons=entry.reasons),
            entry,
        )
    if (
        not recorded_opening.decision_id
        or recorded_opening.signal_source_identity != opening.source_identity
        or re.fullmatch(r"[0-9a-f]{64}", recorded_opening.answer_sha256) is None
        or recorded_opening.reviewed_at.utcoffset() is None
        or recorded_opening.reviewed_at < opening.confirmed_at
        or not opening.completed or entry.evidence.cross != "GOLDEN" or entry.evidence.confirmed_range
        or entry.evidence.volume_ratio is None or entry.evidence.actual_volume <= 0
        or near_zero is None or entry.evidence.near_zero_basis != "POST_HOC" or entry.evidence.near_zero != "NEAR"
        or (near_zero.source_identity, near_zero.reviewed_at) != (
            recorded_opening.answer_sha256, recorded_opening.reviewed_at,
        )
    ):
        raise ValueError("JM_RESEARCH_RECORDED_OPENING_IDENTITY")
    intent = EntryIntent(
        recorded_opening.decision_id, opening.product, opening.contract, "LONG",
        opening.confirmed_at, opening.frequency, opening.bar_end, opening.trading_day,
    )
    return JmResearchStep(
        replace(decision, state=replace(decision.state, pending_entry=intent),
                status="OPEN", reasons=("SEALED_ACTUAL_VOLUME_OWNER_OPENING",)),
        entry, recorded_opening.answer_sha256,
    )


def apply_jm_research_fill(state: DecisionState, fill: FillReceipt) -> DecisionState:
    """Consume a simulated fill and initialize the confirmed 15m opening episode."""
    if fill.action != "OPEN":
        return apply_fill(state, fill)
    return apply_fill(
        state, fill, episode_evidence_id=f"{fill.fill_id}:opening-zero-first-breaks",
        exit_rule_version=JM_15M_LONG_EXIT_V2,
    )
