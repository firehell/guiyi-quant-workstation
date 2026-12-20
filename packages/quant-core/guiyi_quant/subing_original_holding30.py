"""Owner review 14: completed managing death crosses and the B16/B20 exit chain."""

from dataclasses import dataclass, fields, replace
from datetime import datetime

from . import subing_original_holding29 as prior
from .subing_original.exits import ExitObligation


POLICY = 'subing_original_holding30'
OWNER_SHA = '31c88086219be58043e59651372dc751ed92f0377de3b651c43c77bad79554d6'
DEATH_REDUCE = 'B17_MANAGING_DEATH_CROSS_REDUCE_ONE'
B20_CLEAR = 'B20_THIRD_PREVIOUS_LOW_CLEAR_LAST_TWO_AFTER_B16'
old = prior.prior
BaseState = old.long22.LongHoldingState


@dataclass(frozen=True)
class B16Execution:
    exit: ExitObligation
    bar_end: datetime
    basis_frequency: str
    basis_since: datetime
    fill_id: str | None = None
    fill_at: datetime | None = None


@dataclass(frozen=True)
class LongHoldingState(BaseState):
    b16_execution: B16Execution | None = None


def _carry(state, witness):
    if witness is not None:
        held = state.exit_state
        if (held is None or (held.position_id, held.contract, held.basis_frequency, held.basis_since)
                != (witness.exit.position_id, witness.exit.contract, witness.basis_frequency, witness.basis_since)):
            witness = None
    return LongHoldingState(**{field.name: getattr(state, field.name) for field in fields(BaseState)},
                            b16_execution=witness)


def _obligation(state, bar, action, quantity, reason, sources):
    held = state.exit_state
    return ExitObligation(f'{held.position_id}:{POLICY}:{action}:{bar.bar_end.isoformat()}',
                          held.position_id, held.contract, action, quantity, quantity, bar.confirmed_at,
                          (reason,), (POLICY, OWNER_SHA, *sources))


def _qualifies_b20(state, step, bar, witness):
    tracked = step.state.previous_low_sequence
    held = state.exit_state
    return (witness is not None and witness.fill_id in state.fill_ids and witness.fill_at is not None
            and witness.exit.quantity == 1 and witness.exit.reasons == (prior.B16,)
            and (held.position_id, state.contract, held.basis_frequency, held.basis_since)
            == (witness.exit.position_id, witness.exit.contract, witness.basis_frequency, witness.basis_since)
            and witness.bar_end <= witness.exit.confirmed_at < witness.fill_at < bar.confirmed_at
            and state.quantity == 2 and held.reduced_again_on_previous_low
            and tracked is not None and tracked.prefix_proven and tracked.observed_breaks == 3
            and tracked.second_at == witness.bar_end == bar.previous_bar_end and tracked.last_break_at == bar.bar_end
            and tracked.intervening_before_second == 1 and bar.ema21 is not None and bar.close > bar.ema21)


def advance_jm_research(state, frame, *, adverse_macd=None, previous_confirmed_at=None, far_evidence=None, **options):
    """Review a completed death cross independently of distance and shape."""
    if far_evidence is not None:
        raise ValueError(prior.RETROSPECTIVE_REVIEW)
    result = prior.advance_jm_research(state, frame, adverse_macd=adverse_macd,
                                       previous_confirmed_at=previous_confirmed_at, **options)
    step, held, bar = result.decision, state.exit_state, frame.exit
    witness = getattr(state, 'b16_execution', None)
    consumed = (held is not None and bar is not None and bar.frequency == held.basis_frequency
                and step.state.exit_state is not None and step.state.exit_state.last_bar_end == bar.bar_end
                and held.last_bar_end != bar.bar_end)
    if not consumed:
        return replace(result, decision=replace(step, state=_carry(step.state, witness)))

    current = step.exit
    stronger = current is not None and current.action == 'CLEAR'
    if not stronger and _qualifies_b20(state, step, bar, witness):
        action = _obligation(state, bar, 'CLEAR', 2, B20_CLEAR, (witness.exit.intent_id, witness.fill_id))
        step = old._long_decision(step, pending=action, status='EXIT_INTENT', reasons=action.reasons)
    if step.status == 'EXIT_INTENT' and step.exit.reasons == (prior.B16,):
        witness = B16Execution(step.exit, bar.bar_end, bar.frequency, held.basis_since)

    if adverse_macd is not None:
        diagnostic = (old.FAR_UNKNOWN, old.DIVERGENCE)
        reasons = tuple(reason for reason in step.reasons if reason not in diagnostic)
        current = step.exit
        original_reverse = current is not None and current.reasons == (old.short27.A20,)
        if not original_reverse and (current is not None or held.pending is not None):
            step = replace(step, reasons=tuple(dict.fromkeys((*reasons, old.KEEP_EXIT))))
        elif state.quantity == 1:
            step = old._long_decision(step, pending=None, status='WAIT_EVIDENCE',
                                      reasons=tuple(dict.fromkeys((*reasons, old.WAIT_LAST))))
        elif bar.ema21 is not None:
            action = _obligation(state, bar, 'REDUCE', 1, DEATH_REDUCE, (adverse_macd.source_identity,))
            reasons = tuple(reason for reason in reasons if reason not in (old.short27.A20, old.short27.PENDING_A20))
            step = old._long_decision(step, pending=action, status='EXIT_INTENT',
                                      reasons=tuple(dict.fromkeys((*action.reasons, *reasons))))
        else:
            step = replace(step, reasons=reasons)
    return replace(result, decision=replace(step, state=_carry(step.state, witness)))


def apply_jm_research_fill(state, fill):
    """Make B20 eligible only through the journal's acknowledged B16 fill."""
    witness = getattr(state, 'b16_execution', None)
    updated = prior.apply_jm_research_fill(state, fill)
    if witness is not None and fill.decision_id == witness.exit.intent_id:
        if fill.quantity != 1 or witness.fill_id is not None or fill.fill_at <= witness.exit.confirmed_at:
            raise ValueError('HOLDING30_B16_FILL_IDENTITY')
        witness = replace(witness, fill_id=fill.fill_id, fill_at=fill.fill_at)
    return _carry(updated, witness)
