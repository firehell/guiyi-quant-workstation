"""Keep size-dependent short exits unresolved while an earlier S1 action is unknown."""

from dataclasses import replace

from . import subing_original_holding22 as reviewed


POLICY = 'subing_original_holding25'
WAIT_PRIOR_HIGH = 'S2_REDUCTION_BLOCKED_BY_UNRESOLVED_S1'
start_short = reviewed.start_short
apply_short_fill = reviewed.apply_short_fill


def has_unresolved_protection(state):
    return state.unresolved_high_protection or bool(state.unresolved_structure)


def advance_short(state, frame, *, golden=None):
    """Advance completed evidence without booking a reduction against a guessed remainder."""
    step = reviewed.advance_short(state, frame, golden=golden)
    if step.status != 'EXIT_INTENT':
        return step
    updated, obligation = step.state, step.exit
    decision = updated.position.decision
    pending = state.position.decision.exit_state.pending
    if obligation.action == 'REDUCE' and (state.unresolved_high_protection or updated.unresolved_high_protection):
        reasons = tuple(dict.fromkeys((*step.reasons, WAIT_PRIOR_HIGH)))
        review = reviewed.ShortReductionReview(frame.bar.bar_end, frame.bar.confirmed_at,
                                               obligation.reasons, (POLICY, *obligation.evidence_ids))
        decision = replace(decision, exit_state=replace(decision.exit_state, pending=pending))
        updated = replace(updated, position=replace(updated.position, decision=decision),
                          first_high_intent=state.first_high_intent, safe_handover_run=0,
                          unresolved_structure=(*updated.unresolved_structure, review))
        return reviewed.ShortStep(updated, 'EXIT_PENDING' if pending else 'WAIT_EVIDENCE', reasons, pending)

    identity = f'{obligation.position_id}:{POLICY}:{obligation.action}:{frame.bar.bar_end.isoformat()}'
    new_exit = replace(obligation, intent_id=identity, evidence_ids=(POLICY, *obligation.evidence_ids))
    first_high_intent = identity if updated.first_high_intent == obligation.intent_id else updated.first_high_intent
    decision = replace(decision, exit_state=replace(decision.exit_state, pending=new_exit))
    updated = replace(updated, position=replace(updated.position, decision=decision),
                      first_high_intent=first_high_intent)
    return replace(step, state=updated, exit=new_exit)


def record_short_handover(state, **evidence):
    if has_unresolved_protection(state):
        raise ValueError('HOLDING25_SHORT_HANDOVER_UNRESOLVED_PROTECTION')
    return reviewed.record_short_handover(state, **evidence)
