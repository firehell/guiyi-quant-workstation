"""Offline SuBing Original JM decisions incorporating the first owner review."""

from dataclasses import dataclass, fields, replace
from datetime import datetime
from decimal import Decimal

from .subing_original.decision import DecisionFrame, DecisionState, DecisionStep, FillReceipt, advance
from .subing_original.entry import ORIGINAL_REVIEWED
from .subing_original.exits import ExitObligation, JM_15M_LONG_EXIT_V2, change_basis, evaluate_exit
from .subing_original.holding import HandoverResult, HoldingPeriod, JM_LONG_15M_HANDOVER
from .subing_original_entry_v5 import JmLongEntryDecisionV5, evaluate_jm_15m_long_v5
from .subing_original_jm_research import RecordedOpening, advance_jm_research as previous_advance
from .subing_original_jm_research import apply_jm_research_fill as previous_apply_fill
from .subing_original_position_v2 import first_reduction_quantity


POLICY = "subing_original_jm_owner_review_01_v3"
EVIDENCE = "OWNER_ORIGINAL_REVIEW_01_JM"
HANDOVER_30M = f"{EVIDENCE}:T1"
HANDOVER_60M = f"{EVIDENCE}:T2"
_EMA_EVIDENCE = {"15m": "B4", "30m": "EMA21", "60m": "T4"}
_UNCONFIRMED_CONTEXT = {"ACTIVE_BASIS_CONFIRMED_RANGE_MISSING", "ACTIVE_BASIS_TOP_DIVERGENCE_UNCONFIRMED"}


@dataclass(frozen=True)
class ConfirmedRangeLower:
    product: str
    contract: str
    frequency: str
    evidence_id: str
    confirmed_bar_end: datetime
    confirmed_at: datetime
    lower: Decimal


@dataclass(frozen=True)
class ConfirmedTopDivergence:
    product: str
    contract: str
    frequency: str
    evidence_id: str
    confirmed_bar_end: datetime
    confirmed_at: datetime
    first_bar_end: datetime
    second_bar_end: datetime
    first_high: Decimal
    second_high: Decimal
    first_dif: Decimal
    second_dif: Decimal


@dataclass(frozen=True)
class HoldingProgress:
    qualified_run: int = 0
    handover_blocked: bool = False
    restarted_15m: bool = False
    prior_low_sequence_proven: bool = True
    range_lower: ConfirmedRangeLower | None = None
    top_divergence: ConfirmedTopDivergence | None = None
    consumed_structure_ids: frozenset[str] = frozenset()
    last_close: Decimal | None = None


@dataclass(frozen=True)
class JmResearchState(DecisionState):
    holding_progress: HoldingProgress = HoldingProgress()


@dataclass(frozen=True)
class JmResearchStep:
    decision: DecisionStep
    entry: JmLongEntryDecisionV5 | None = None
    opening_answer_sha256: str | None = None


def _typed_state(state: DecisionState) -> JmResearchState:
    if isinstance(state, JmResearchState):
        return state
    if state.exit_state is not None and state.exit_state.last_bar_end is not None:
        raise ValueError("JM_OWNER_REVIEW_HOLDING_PREFIX_UNPROVEN")
    return JmResearchState(**{field.name: getattr(state, field.name) for field in fields(DecisionState)})


def _valid_decimal(value, *, positive=False):
    return isinstance(value, Decimal) and value.is_finite() and (not positive or value > 0)


def _update_structure(progress, state, bar, range_lower, top_divergence):
    for proof in (range_lower, top_divergence):
        if proof is not None and (
            (proof.product, proof.contract, proof.frequency) != (state.product, state.contract, bar.frequency)
            or not proof.evidence_id.strip()
            or proof.confirmed_at.utcoffset() is None or proof.confirmed_bar_end.utcoffset() is None
            or not proof.confirmed_bar_end <= proof.confirmed_at <= bar.confirmed_at
            or proof.confirmed_bar_end > bar.bar_end
        ):
            raise ValueError("JM_OWNER_REVIEW_STRUCTURE_SCOPE_OR_CLOCK")
    if range_lower is not None:
        if not _valid_decimal(range_lower.lower, positive=True):
            raise ValueError("JM_OWNER_REVIEW_RANGE_LOWER")
        if progress.range_lower and range_lower != progress.range_lower and (
            range_lower.evidence_id == progress.range_lower.evidence_id
            or range_lower.confirmed_bar_end <= progress.range_lower.confirmed_bar_end
        ):
            raise ValueError("JM_OWNER_REVIEW_RANGE_IDENTITY")
        progress = replace(progress, range_lower=range_lower)
    if top_divergence is not None:
        proof = top_divergence
        if (
            proof.first_bar_end.utcoffset() is None or proof.second_bar_end.utcoffset() is None
            or not proof.first_bar_end < proof.second_bar_end <= proof.confirmed_bar_end
            or not all(_valid_decimal(x, positive=True) for x in (proof.first_high, proof.second_high))
            or not all(_valid_decimal(x) for x in (proof.first_dif, proof.second_dif))
            or not (proof.second_high > proof.first_high and proof.second_dif < proof.first_dif)
        ):
            raise ValueError("JM_OWNER_REVIEW_DIVERGENCE_GEOMETRY")
        if progress.top_divergence and proof != progress.top_divergence and (
            proof.evidence_id == progress.top_divergence.evidence_id
            or proof.confirmed_bar_end <= progress.top_divergence.confirmed_bar_end
        ):
            raise ValueError("JM_OWNER_REVIEW_DIVERGENCE_IDENTITY")
        progress = replace(progress, top_divergence=proof)
    return progress


def _obligation(state, bar, action, quantity, signals):
    reasons = tuple(reason for reason, _ in signals)
    evidence = tuple(dict.fromkeys((POLICY, *(item for _, identifiers in signals for item in identifiers))))
    return ExitObligation(
        f"{state.exit_state.position_id}:{POLICY}:{action}:{bar.bar_end.isoformat()}",
        state.exit_state.position_id, state.contract, action, quantity, quantity, bar.confirmed_at, reasons, evidence,
    )


def _signals(state, previous, bar, previous_close):
    progress = state.holding_progress
    held = state.exit_state
    broken = bar.previous_low is not None and bar.close < bar.previous_low
    ema_break = bar.ema21 is not None and bar.close < bar.ema21
    above_ema = bar.ema21 is not None and bar.close > bar.ema21
    clear, reduce, unresolved = [], [], []
    used = set()
    if ema_break:
        clear.append(("ACTIVE_BASIS_EMA21", (f"{EVIDENCE}:{_EMA_EVIDENCE[bar.frequency]}",)))
        if broken:
            clear.append(("ACTIVE_BASIS_PREVIOUS_LOW", ()))

    if broken:
        if bar.frequency == "15m" and not ema_break:
            if (
                above_ema and previous.first_break_at is None and not previous.reduced_once
                and previous.episode_evidence_id and previous.consecutive_observations
                and progress.prior_low_sequence_proven
            ):
                reduce.append(("JM_15M_FIRST_PREVIOUS_LOW", (JM_15M_LONG_EXIT_V2, previous.episode_evidence_id)))
            else:
                # Retain the previously confirmed 15m second-break shapes.
                old = evaluate_exit(
                    replace(previous, pending=None), replace(bar, range_broken=None, divergence=None, raw_macd_cross=False),
                    quantity=state.quantity,
                )
                if old.intent is not None and progress.prior_low_sequence_proven:
                    signals = clear if old.intent.action == "CLEAR" else reduce
                    signals.append((old.intent.reasons[0], old.intent.evidence_ids))
                else:
                    unresolved.extend(old.reasons or ("ACTIVE_BASIS_PREVIOUS_LOW_UNCONFIRMED",))
        elif bar.frequency == "30m" and progress.prior_low_sequence_proven and above_ema:
            if held.first_break_at is None and not held.reduced_once:
                reduce.append(("JM_HANDED_30M_FIRST_PREVIOUS_LOW", (f"{EVIDENCE}:B1",)))
            elif held.first_break_at is not None and held.reduced_once:
                evidence = "B2" if held.intervening_bars == 0 else "B3"
                clear.append(("JM_HANDED_30M_SECOND_PREVIOUS_LOW", (f"{EVIDENCE}:{evidence}",)))
            else:
                unresolved.append("ACTIVE_BASIS_PREVIOUS_LOW_ORDERING_UNPROVEN")
        elif not ema_break:
            unresolved.append("ACTIVE_BASIS_PREVIOUS_LOW_UNCONFIRMED")

    lower = progress.range_lower
    range_cross = (
        lower is not None and lower.confirmed_at < bar.confirmed_at and lower.confirmed_bar_end < bar.bar_end
        and bar.close < lower.lower and lower.evidence_id not in progress.consumed_structure_ids
    )
    if range_cross:
        used.add(lower.evidence_id)
        if previous_close is not None and previous_close >= lower.lower and above_ema:
            reduce.append(("ACTIVE_BASIS_CONFIRMED_RANGE_LOWER", (f"{EVIDENCE}:B5", lower.evidence_id)))
        elif not ema_break:
            unresolved.append("FIRST_CONFIRMED_RANGE_CROSS_UNPROVEN")
    elif bar.range_broken and lower is None and not ema_break:
        unresolved.append("ACTIVE_BASIS_CONFIRMED_RANGE_MISSING")

    divergence = progress.top_divergence
    later_death = (
        divergence is not None and divergence.confirmed_at < bar.confirmed_at
        and divergence.confirmed_bar_end < bar.bar_end and bar.raw_macd_cross
    )
    if later_death and divergence.evidence_id not in progress.consumed_structure_ids:
        used.add(divergence.evidence_id)
        if above_ema and bar.previous_low is not None and (not broken or reduce or clear):
            reduce.append(("ACTIVE_BASIS_TOP_DIVERGENCE_DEATH_CROSS", (f"{EVIDENCE}:B6", divergence.evidence_id)))
        elif not ema_break:
            unresolved.append("TOP_DIVERGENCE_EXIT_CONTEXT_UNPROVEN")
    elif divergence is None and bar.divergence and not ema_break:
        unresolved.append("ACTIVE_BASIS_TOP_DIVERGENCE_UNCONFIRMED")
    if bar.ema21 is None:
        unresolved.append("ACTIVE_BASIS_EMA21_MISSING")
    if bar.previous_low is None:
        unresolved.append("ACTIVE_BASIS_PREVIOUS_LOW_MISSING")
    return clear, reduce, tuple(dict.fromkeys(unresolved)), used


def _manage_holding(state, frame, bar, *, range_lower, top_divergence, active_bar_started_at, previous_close):
    old = state.exit_state
    progress = _update_structure(state.holding_progress, state, bar, range_lower, top_divergence)
    if active_bar_started_at is not None and (
        active_bar_started_at.utcoffset() is None or active_bar_started_at >= bar.bar_end
        or bar.previous_bar_end is not None and active_bar_started_at < bar.previous_bar_end
    ):
        raise ValueError("JM_OWNER_REVIEW_ACTIVE_BAR_START")
    if previous_close is not None and (
        not _valid_decimal(previous_close, positive=True) or progress.last_close not in (None, previous_close)
    ):
        raise ValueError("JM_OWNER_REVIEW_PREVIOUS_CLOSE")
    if (
        bar.previous_bar_end is None or (bar.previous_bar_end != old.last_bar_end if old.last_bar_end is not None
                                        else bar.previous_bar_end > state.period.active_since)
    ):
        raise ValueError("JM_OWNER_REVIEW_ACTIVE_SEQUENCE_UNPROVEN")
    baseline = previous_close if progress.last_close is None else progress.last_close
    held = replace(old, last_bar_end=bar.bar_end, last_confirmed_at=bar.confirmed_at)
    if old.first_break_at is not None and bar.previous_low is not None and bar.close >= bar.previous_low:
        held = replace(held, intervening_bars=old.intervening_bars + 1)
    state = replace(state, exit_state=held, holding_progress=progress)
    clear, reduce, unresolved, used = _signals(state, old, bar, baseline)
    action = None
    pending = old.pending
    if clear and (pending is None or pending.action == "REDUCE"):
        action = _obligation(state, bar, "CLEAR", state.quantity, clear + reduce)
    elif reduce and pending is None and not (set(unresolved) - _UNCONFIRMED_CONTEXT):
        quantity = first_reduction_quantity(state.quantity)
        known_15m_partial = bar.frequency == "15m" and state.quantity == 3 and old.reduced_once and (
            "JM_15M_FIRST_PREVIOUS_LOW" in {reason for reason, _ in reduce}
        )
        if known_15m_partial:
            action = _obligation(state, bar, "REDUCE", 1, reduce)
        elif quantity is not None and not old.reduced_once:
            action = _obligation(state, bar, "REDUCE", quantity, reduce)
        else:
            unresolved = ("SUBSEQUENT_REDUCTION_UNCONFIRMED" if old.reduced_once
                          else "FIRST_REDUCTION_ROUNDING_UNCONFIRMED",)
    if action and action.action == "REDUCE":
        previous_low_reduction = any(reason.endswith("FIRST_PREVIOUS_LOW") for reason in action.reasons)
        if previous_low_reduction:
            held = replace(held, first_break_at=bar.bar_end, intervening_bars=0)
    broken = bar.previous_low is not None and bar.close < bar.previous_low
    if bar.frequency in ("15m", "30m") and (
        bar.previous_low is None or bar.ema21 is None or (broken and not action and pending is None)
    ):
        progress = replace(progress, prior_low_sequence_proven=False)
    held = replace(held, pending=action or pending)
    progress = replace(progress, last_close=bar.close, consumed_structure_ids=progress.consumed_structure_ids | used)
    state = replace(state, exit_state=held, holding_progress=progress)
    if action or pending:
        restarted = bar.frequency == "15m" and broken
        blocked = bar.frequency == "30m" or (not restarted and (progress.handover_blocked or action is not None))
        progress = replace(
            progress, qualified_run=0, handover_blocked=blocked, restarted_15m=progress.restarted_15m or restarted,
        )
        state = replace(state, holding_progress=progress)
        return DecisionStep(state, "EXIT_INTENT" if action else "EXIT_PENDING", held.pending.reasons, exit=held.pending)
    return _continue_holding(state, frame, bar, active_bar_started_at, broken, unresolved)


def _continue_holding(state, frame, bar, started_at, broken, unresolved):
    progress = state.holding_progress
    frequency = bar.frequency
    if frequency == "60m":
        return DecisionStep(state, "WAIT_EVIDENCE" if unresolved else "HOLD", unresolved or ("KEEP_HOLDING_BASIS",))
    if broken:
        progress = replace(
            progress, qualified_run=0, handover_blocked=frequency == "30m",
            restarted_15m=progress.restarted_15m or frequency == "15m",
        )
    elif unresolved:
        progress = replace(progress, qualified_run=0, handover_blocked=True)
    elif frequency == "30m" and started_at is None:
        progress = replace(progress, qualified_run=0, handover_blocked=True)
    elif not progress.handover_blocked and (frequency == "15m" or started_at >= state.period.active_since):
        progress = replace(progress, qualified_run=progress.qualified_run + 1)
    state = replace(state, holding_progress=progress)
    if unresolved or progress.qualified_run < 6:
        context = ("FIRST_COMPLETE_30M_BAR_START_UNPROVEN",) if frequency == "30m" and started_at is None else ()
        return DecisionStep(
            state, "WAIT_EVIDENCE" if unresolved else "HOLD", unresolved or context or ("CONTINUE_ACTIVE_BASIS",),
        )
    if frequency == "30m" and (
        not _valid_decimal(frame.gross_floating) or frame.gross_floating <= 0
        or frame.mark_at is None or not bar.bar_end <= frame.mark_at <= frame.at
    ):
        return DecisionStep(state, "WAIT_EVIDENCE", ("HANDOVER_60M_POSITIVE_FLOATING_UNPROVEN",))
    if frequency == "15m":
        evidence = HANDOVER_30M if progress.restarted_15m else JM_LONG_15M_HANDOVER
        target, reason = "30m", "SIX_COMPLETED_15M_BARS_PROTECTED_PREVIOUS_LOW"
    else:
        target, evidence, reason = "60m", HANDOVER_60M, "SIX_COMPLETE_30M_BARS_AND_POSITIVE_FLOATING"
    period = HoldingPeriod("15m", target, frame.at, evidence)
    technical = change_basis(state.exit_state, target, frame.at)
    state = replace(state, period=period, exit_state=technical, holding_progress=HoldingProgress())
    return DecisionStep(state, "HANDOVER", (reason,), handover=HandoverResult(period, "HANDOVER", (reason,)))


def advance_jm_research(
    state: DecisionState, frame: DecisionFrame, *,
    range_lower: ConfirmedRangeLower | None = None, top_divergence: ConfirmedTopDivergence | None = None,
    active_bar_started_at: datetime | None = None, previous_close: Decimal | None = None,
    recorded_opening: RecordedOpening | None = None, **entry_options,
) -> JmResearchStep:
    """Advance the reviewed JM long policy on one completed frame."""
    state = _typed_state(state)
    if state.product != "jm" or frame.approval is not None or frame.entry_policy != ORIGINAL_REVIEWED:
        raise ValueError("JM_OWNER_REVIEW_DECISION_SCOPE")
    opening = frame.entry
    bar = frame.exit
    if opening is not None and (
        (opening.product, opening.contract, opening.frequency) != ("jm", state.contract, "15m")
        or opening.confirmed_at != frame.at
    ):
        raise ValueError("JM_OWNER_REVIEW_ENTRY_FRAME")
    if bar is not None and (
        (bar.product, bar.contract, bar.confirmed_at) != ("jm", state.contract, frame.at)
        or bar.case_reduce_evidence_id is not None or bar.ema_close_evidence_id is not None
    ):
        raise ValueError("JM_OWNER_REVIEW_EXIT_FRAME")
    baseline = advance(state, replace(frame, entry=None, exit=None, upper=None, continuation=None))
    if state.quantity:
        period, held = state.period, state.exit_state
        if (
            (period.entry_frequency, held.side, held.rule_version) != ("15m", "LONG", JM_15M_LONG_EXIT_V2)
            or period.active_frequency not in ("15m", "30m", "60m")
            or period.active_frequency == "30m" and period.handover_evidence_id not in (JM_LONG_15M_HANDOVER, HANDOVER_30M)
            or period.active_frequency == "60m" and period.handover_evidence_id != HANDOVER_60M
            or recorded_opening is not None
        ):
            raise ValueError("JM_OWNER_REVIEW_HOLDING_SCOPE")
        due = (
            bar is not None and bar.frequency == period.active_frequency and bar.bar_end > period.active_since
            and (held.last_bar_end is None or bar.bar_end > held.last_bar_end)
        )
        if not due:
            if range_lower is not None or top_divergence is not None or active_bar_started_at is not None:
                raise ValueError("JM_OWNER_REVIEW_ACTIVE_OBSERVATION_REQUIRED")
            if bar is not None and bar.frequency != period.active_frequency and not baseline.exit:
                baseline = replace(baseline, reasons=("INACTIVE_PERIOD_OBSERVATION_ONLY",))
            return JmResearchStep(baseline)
        return JmResearchStep(_manage_holding(
            baseline.state, frame, bar, range_lower=range_lower, top_divergence=top_divergence,
            active_bar_started_at=active_bar_started_at, previous_close=previous_close,
        ))
    if recorded_opening is not None and (opening is None or state.pending_entry is not None):
        raise ValueError("JM_OWNER_REVIEW_RECORDED_OPENING_SCOPE")
    if opening is None or state.pending_entry is not None:
        return JmResearchStep(baseline)
    entry = evaluate_jm_15m_long_v5(opening, **entry_options)
    if recorded_opening is not None:
        old = previous_advance(state, frame, recorded_opening=recorded_opening, **{
            name: entry_options[name] for name in ("near_zero", "daily_context", "prior_local_ema21", "volume_scenario")
            if name in entry_options
        })
        return JmResearchStep(old.decision, entry, old.opening_answer_sha256)
    return JmResearchStep(
        replace(baseline, state=replace(baseline.state, pending_entry=entry.intent), status=entry.status, reasons=entry.reasons),
        entry,
    )


def apply_jm_research_fill(state: DecisionState, fill: FillReceipt) -> JmResearchState:
    """Book a confirmed fill through the existing independent execution receipt."""
    updated = previous_apply_fill(_typed_state(state), fill)
    if fill.action == "OPEN":
        return replace(updated, exit_state=replace(updated.exit_state, last_bar_end=None))
    return updated if updated.quantity else replace(updated, holding_progress=HoldingProgress())
