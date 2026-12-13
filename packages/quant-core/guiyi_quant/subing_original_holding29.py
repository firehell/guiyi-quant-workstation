"""Offline holding decisions for review 13, with retrospective labels kept separate."""

from dataclasses import dataclass, replace
from decimal import Decimal

from . import subing_original_holding28 as prior
from .subing_original.exits import ExitObservation


POLICY = 'subing_original_holding29'
OWNER_SHA = '3f53064864941dcd7dc88d809b499c65aa7eae281413d36ff09e58a19513f4ad'
B16 = 'B16_ONE_UNBROKEN_BAR_SECOND_PREVIOUS_LOW_REDUCE_ONE'
B16_UNPROVEN = 'B16_ABOVE_EMA_SEPARATION_OR_FIRST_REDUCTION_UNPROVEN'
RETROSPECTIVE_REVIEW = 'HOLDING29_RETROSPECTIVE_REVIEW_NOT_DECISION_INPUT'


@dataclass(frozen=True)
class B16Separation:
    observation: ExitObservation
    candle_low: Decimal
    source_identity: str


def _separated(proof, bar):
    if proof is None:
        return False
    if (not isinstance(proof, B16Separation) or proof.observation != bar or not proof.source_identity.strip()
            or type(proof.candle_low) is not Decimal or not proof.candle_low.is_finite()
            or not 0 < proof.candle_low <= bar.close):
        raise ValueError('HOLDING29_B16_SEPARATION_IDENTITY')
    return bar.ema21 is not None and proof.candle_low > bar.ema21


def advance_short(state, frame, *, adverse_macd=None, far_evidence=None):
    """Evaluate short management from completed market and execution facts."""
    if far_evidence is not None:
        raise ValueError(RETROSPECTIVE_REVIEW)
    return prior.advance_short(state, frame, adverse_macd=adverse_macd)


def advance_jm_research(state, frame, *, b16_separation=None, owner_sha=None, far_evidence=None, **options):
    """Apply completed-bar long decisions, keeping EMA precedence."""
    if far_evidence is not None:
        raise ValueError(RETROSPECTIVE_REVIEW)
    result = prior.advance_jm_research(state, frame, **options)
    step, bar, held = result.decision, frame.exit, state.exit_state
    tracked = getattr(step.state, 'previous_low_sequence', None)
    if (bar is None or held is None or tracked is None or held.basis_frequency != bar.frequency
            or held.last_bar_end == bar.bar_end or tracked.second_at != bar.bar_end
            or tracked.intervening_before_second != 1 or prior.B15_WAIT not in step.reasons):
        return result
    if step.exit is not None or held.pending is not None or bar.ema21 is None or not bar.close > bar.ema21:
        return result
    first = state.first_15m if bar.frequency == '15m' else state.first_30m_reduction
    if (not _separated(b16_separation, bar) or owner_sha != OWNER_SHA
            or state.quantity != 3 or not tracked.prefix_proven or not state.holding_progress.prior_low_sequence_proven
            or not prior.long22._settled(first, state, tracked) or first.requested != 1
            or not first.settled_at < bar.confirmed_at):
        step = replace(step, reasons=tuple(B16_UNPROVEN if why == prior.B15_WAIT else why for why in step.reasons))
        return replace(result, decision=step)

    evidence = (POLICY, owner_sha, b16_separation.source_identity, first.intent_id,
                *(receipt.fill_id for receipt in first.receipts))
    action = prior.long22._obligation(state, bar, 'REDUCE', 1, (B16,), *evidence)
    action = replace(action, intent_id=f'{held.position_id}:{POLICY}:REDUCE:{bar.bar_end.isoformat()}',
                     evidence_ids=evidence)
    cross_labels = (prior.FAR_UNKNOWN,) if prior.FAR_UNKNOWN in step.reasons else ()
    crossed = options.get('adverse_macd') is not None
    reasons = (*action.reasons, *cross_labels, *((prior.KEEP_EXIT,) if crossed else ()))
    step = prior._long_decision(step, pending=action, status='EXIT_INTENT', reasons=reasons)
    return replace(result, decision=replace(step, state=replace(step.state, long_gap_at=bar.bar_end)))


def apply_jm_research_fill(state, fill):
    """Mark the second previous-low reduction only on an acknowledged receipt."""
    pending = state.exit_state.pending if state.exit_state else None
    updated = prior.apply_jm_research_fill(state, fill)
    if (pending is not None and pending.reasons == (B16,) and fill.decision_id == pending.intent_id
            and updated.exit_state is not None and updated.exit_state.pending is None):
        updated = replace(updated, exit_state=replace(updated.exit_state, reduced_again_on_previous_low=True))
    return updated
