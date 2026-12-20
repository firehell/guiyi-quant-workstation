"""Owner review 15's strict completed-close EMA21 protection for offline holding."""

from dataclasses import replace

from . import subing_original_holding29 as shorts
from . import subing_original_holding30 as longs
from .subing_original.exits import ExitObligation


POLICY = 'subing_original_holding31'
OWNER_SHA = '3afe89314cce84074018950d0404d2ae8da95a4d52a1e44bf8e93e4c31a27612'
B19 = 'B19_STRICT_MANAGING_CLOSE_THROUGH_EMA21'
LONG_EMA = 'ACTIVE_BASIS_EMA21'
SHORT_EMA = shorts.prior.long22.SHORT_EMA


def strict_ema_breach(side, bar):
    """Use the verified managing bar's exact close and EMA21."""
    if side not in ('LONG', 'SHORT'):
        raise ValueError('HOLDING31_EMA_SIDE')
    if bar.ema21 is None:
        return False
    return bar.close < bar.ema21 if side == 'LONG' else bar.close > bar.ema21


def _consumed(before, after, bar):
    if before is None or after is None or bar is None:
        return False
    return (before.product == bar.product and before.contract == bar.contract
            and before.basis_frequency == after.basis_frequency == bar.frequency
            and before.basis_since == after.basis_since < bar.bar_end
            and before.last_bar_end != bar.bar_end and after.last_bar_end == bar.bar_end
            and after.last_confirmed_at == bar.confirmed_at)


def _clear(state, bar, pending, reason):
    held = state.exit_state
    scope = (pending.reasons, pending.evidence_ids) if pending is not None and pending.action == 'CLEAR' else ((), ())
    reasons = tuple(dict.fromkeys((reason, B19, *scope[0])))
    evidence = tuple(dict.fromkeys((POLICY, OWNER_SHA, *scope[1])))
    return ExitObligation(f'{held.position_id}:{POLICY}:CLEAR:{bar.bar_end.isoformat()}',
                          held.position_id, held.contract, 'CLEAR', state.quantity, state.quantity,
                          bar.confirmed_at, reasons, evidence)


def advance_jm_research(state, frame, **options):
    result = longs.advance_jm_research(state, frame, **options)
    step, bar, held = result.decision, frame.exit, state.exit_state
    if (not _consumed(held, step.state.exit_state, bar) or not strict_ema_breach('LONG', bar)
            or held.pending is not None and held.pending.action == 'CLEAR'):
        return result
    action = _clear(state, bar, step.exit, LONG_EMA)
    reasons = tuple(dict.fromkeys((*action.reasons, *step.reasons)))
    decision = longs.old._long_decision(step, pending=action, status='EXIT_INTENT', reasons=reasons)
    return replace(result, decision=decision)


def advance_short(state, frame, **options):
    before = state.position.decision
    held = before.exit_state
    step = shorts.advance_short(state, frame, **options)
    bar = frame.bar
    if (not frame.coverage_ok or not _consumed(held, step.state.position.decision.exit_state, bar)
            or not strict_ema_breach('SHORT', bar) or held.pending is not None and held.pending.action == 'CLEAR'):
        return step
    action = _clear(before, bar, step.exit, SHORT_EMA)
    updated = step.state.position.decision
    updated = replace(updated, exit_state=replace(updated.exit_state, pending=action))
    position = replace(step.state.position, decision=updated)
    reasons = tuple(dict.fromkeys((*action.reasons, *step.reasons)))
    return replace(step, state=replace(step.state, position=position, safe_handover_run=0),
                   status='EXIT_INTENT', reasons=reasons, exit=action)


apply_jm_research_fill = longs.apply_jm_research_fill
apply_short_fill = shorts.prior.apply_short_fill
