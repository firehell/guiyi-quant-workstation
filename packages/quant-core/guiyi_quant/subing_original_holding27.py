"""Owner-reviewed short management, pending until the account acknowledges a fill."""

from dataclasses import dataclass, fields, replace
from datetime import datetime, timedelta

from . import subing_original_holding25 as previous
from .subing_original.holding import HandoverApproval


POLICY = 'subing_original_holding27'
OWNER_SHA = 'da92d8d9bfe9f83eff43b848cc4bd6c7e20349ead45ce0445b6a5343c23e57ba'
S3 = 'S3_60M_CONSECUTIVE_SECOND_PREVIOUS_HIGH_REDUCE_ONE'
S4 = 'S4_30M_THIRD_PREVIOUS_HIGH_CLEAR_LAST_ONE'
T5 = 'T5_SHORT_SIX_SAFE_COMPLETED_BARS'
A20 = 'A20_MANAGING_REVERSE_CROSS_REDUCE_ONE'
PENDING_A20 = 'A20_REDUCTION_REQUIRES_RECONCILIATION'
HIGHER = {'15m': '30m', '30m': '60m'}
old = previous.reviewed


@dataclass(frozen=True)
class SecondReduction:
    intent_id: str
    confirmed_at: datetime
    requested: int
    receipts: tuple[tuple[str, datetime, int], ...] = ()


@dataclass(frozen=True)
class UpperBucket:
    start: datetime
    end: datetime
    previous_end: datetime
    source_identity: str


@dataclass(frozen=True)
class ShortHoldingState(old.ShortHoldingState):
    last_above_high: bool = False
    second_reduction: SecondReduction | None = None
    third_observed: bool = False
    first_upper: UpperBucket | None = None


def _promote(state):
    return ShortHoldingState(**{field.name: getattr(state, field.name)
                                for field in fields(old.ShortHoldingState)})


def start_short(position, opening_fill):
    return _promote(previous.start_short(position, opening_fill))


def apply_short_fill(state, fill):
    updated = previous.apply_short_fill(state, fill)
    reduction = state.second_reduction
    if reduction is not None and fill.decision_id == reduction.intent_id:
        reduction = replace(reduction, receipts=(*reduction.receipts, (fill.fill_id, fill.fill_at, fill.quantity)))
    return replace(updated, second_reduction=reduction)


def _issue(step, frame, action, quantity, reasons, sources):
    position = step.state.position
    decision = position.decision
    exit = old._obligation(decision, frame.bar, action, quantity, reasons, *sources)
    exit = replace(exit, intent_id=f'{exit.position_id}:{POLICY}:{action}:{frame.bar.bar_end.isoformat()}',
                   evidence_ids=tuple(dict.fromkeys((POLICY, OWNER_SHA, *exit.evidence_ids))))
    updated = replace(decision, exit_state=replace(decision.exit_state, pending=exit))
    return old.ShortStep(replace(step.state, position=replace(position, decision=updated), safe_handover_run=0),
                         'EXIT_INTENT', tuple(reasons), exit)


def _first_upper(state, frame):
    bucket = state.first_upper
    bar = frame.bar
    if bucket is None or bar.frequency != state.basis[2]:
        return state, False
    if bar.bar_end < bucket.end:
        return state, True
    if (not frame.coverage_ok or bar.bar_end != bucket.end or bar.previous_bar_end != bucket.previous_end
            or frame.previous_confirmed_at is None
            or not bar.previous_bar_end <= frame.previous_confirmed_at <= bar.bar_end):
        raise ValueError('HOLDING27_FIRST_FULL_UPPER_UNPROVEN')
    current = state.position.decision
    held = replace(current.exit_state, last_bar_end=bar.previous_bar_end,
                   last_confirmed_at=frame.previous_confirmed_at)
    return replace(state, first_upper=None, position=replace(state.position,
                   decision=replace(current, exit_state=held))), False


def _settled_second(state, frame):
    reduction = state.second_reduction
    decision = state.position.decision
    if reduction is None or reduction.requested != 2:
        return False
    fills = {fill_id for fill_id, _, _ in reduction.receipts}
    return (len(fills) == len(reduction.receipts) and fills <= decision.fill_ids
            and not fills.intersection((state.opening_fill_id, *state.first_high_fills))
            and sum(qty for _, _, qty in reduction.receipts) == 2
            and all(type(qty) is int and qty > 0 and reduction.confirmed_at < at < frame.bar.confirmed_at
                    for _, at, qty in reduction.receipts))


def _reverse(step, state, frame, adverse_macd):
    if adverse_macd is None:
        return step
    from .subing_original_entry27 import management_reverse_action

    bar = frame.bar
    if not old._cross_matches(adverse_macd, bar):
        raise ValueError('HOLDING27_ADVERSE_CROSS')
    held = state.position.decision.exit_state
    if (bar.previous_bar_end is None or frame.previous_confirmed_at is None
            or not bar.previous_bar_end <= frame.previous_confirmed_at <= bar.bar_end
            or held.last_confirmed_at is not None and frame.previous_confirmed_at != held.last_confirmed_at):
        raise ValueError('HOLDING27_ADVERSE_CROSS_PREDECESSOR')
    outstanding = held.pending is not None or step.exit is not None
    action = management_reverse_action(quantity=state.position.decision.quantity, position_side='SHORT',
                                       active_frequency=state.basis[2], completed_frequency=bar.frequency,
                                       cross_side='LONG', existing_exit=outstanding)
    if action == 'KEEP_EXISTING_EXIT':
        return replace(step, reasons=(*step.reasons, 'A20_KEEP_EXISTING_EXIT'))
    if action == 'WAIT_MANAGEMENT_EMA':
        return replace(step, reasons=(*step.reasons, 'A20_LAST_LOT_WAIT_MANAGING_EMA'), status='WAIT_EVIDENCE',
                       state=replace(step.state, safe_handover_run=0))
    if action != 'REDUCE_ONE':
        return step
    if previous.has_unresolved_protection(step.state) or bar.ema21 is None:
        review = old.ShortReductionReview(bar.bar_end, bar.confirmed_at, (A20,),
                                          (POLICY, OWNER_SHA, adverse_macd.source_identity))
        return replace(step, status='WAIT_EVIDENCE', reasons=(*step.reasons, PENDING_A20),
                       state=replace(step.state, safe_handover_run=0,
                                     unresolved_structure=(*step.state.unresolved_structure, review)))
    return _issue(step, frame, 'REDUCE', 1, (A20,), (adverse_macd.source_identity,))


def advance_short(state, frame, *, golden=None, adverse_macd=None):
    """Apply one completed active bar, retaining stronger and earlier account obligations."""
    state, skip = _first_upper(state, frame)
    if skip:
        held = state.position.decision.exit_state
        if held.pending is not None:
            return old.ShortStep(state, 'EXIT_PENDING', held.pending.reasons, held.pending)
        return old.ShortStep(state, 'OBSERVE', ('T5_WAIT_FIRST_FULL_UPPER',))
    step = previous.advance_short(state, frame, golden=golden)
    bar, decision = frame.bar, state.position.decision
    held, new = decision.exit_state, step.state.position.decision.exit_state
    if (held is None or new is None or not frame.coverage_ok or bar.frequency != state.basis[2]
            or new.last_bar_end != bar.bar_end or held.last_bar_end == bar.bar_end):
        return step
    above = bool(step.state.high_prefix and bar.previous_high is not None and bar.close > bar.previous_high)
    third = above and state.second_high_seen and not state.third_observed
    step = replace(step, state=replace(step.state, last_above_high=above,
                                      third_observed=state.third_observed or third))
    clear = step.exit is not None and step.exit.action == 'CLEAR'
    known_size = (not clear and held.pending is None and state.opened_quantity == 4 and state.first_high_fills
                  and not previous.has_unresolved_protection(state) and bar.ema21 is not None)
    if (known_size and bar.frequency == '60m' and decision.quantity == 3 and not state.second_high_seen
            and state.last_above_high and above and not state.pulled_back
            and 'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED' in step.reasons):
        deferred = step.state.unresolved_structure
        reasons = tuple(dict.fromkeys((S3, *(why for item in deferred for why in item.reasons))))
        sources = (state.first_high_intent, *state.first_high_fills, *(s for item in deferred for s in item.evidence_ids))
        step = replace(step, state=replace(step.state, unresolved_high_protection=False, unresolved_structure=()))
        step = _issue(step, frame, 'REDUCE', 1, reasons, sources)
    elif (known_size and bar.frequency == '30m' and third and decision.quantity == 1
          and _settled_second(state, frame)):
        reduction = state.second_reduction
        step = replace(step, state=replace(step.state, unresolved_high_protection=False))
        step = _issue(step, frame, 'CLEAR', 1, (S4,),
                      (reduction.intent_id, *(receipt[0] for receipt in reduction.receipts)))
    if step.status == 'EXIT_INTENT' and POLICY not in step.exit.evidence_ids:
        intent_id = step.exit.intent_id
        step = _issue(step, frame, step.exit.action, step.exit.quantity, step.exit.reasons, step.exit.evidence_ids)
        if step.state.first_high_intent == intent_id:
            step = replace(step, state=replace(step.state, first_high_intent=step.exit.intent_id))
    step = _reverse(step, state, frame, adverse_macd)
    if (bar.frequency == '30m' and step.status == 'EXIT_INTENT' and old.SHORT_SECOND in step.exit.reasons
            and step.exit.quantity == 2):
        step = replace(step, state=replace(step.state, second_reduction=SecondReduction(
            step.exit.intent_id, step.exit.confirmed_at, 2)))
    return step


def first_complete_upper(frequency, *, sixth_end, confirmed_at, sessions):
    if (frequency not in HIGHER.values() or sixth_end.utcoffset() is None or confirmed_at.utcoffset() is None
            or sixth_end > confirmed_at):
        raise ValueError('HOLDING27_UPPER_SCHEDULE_SCOPE')
    width = timedelta(minutes=int(frequency[:-1]))
    previous_end = None
    for session in sorted(sessions, key=lambda item: item.start):
        if session.known_at > confirmed_at or not session.source_identity:
            continue
        start = session.start
        while start < session.end:
            end = min(start + width, session.end)
            if start >= sixth_end and start + timedelta(minutes=1) > confirmed_at:
                return UpperBucket(start, end, previous_end, session.source_identity) if previous_end is not None else None
            previous_end = end
            start = end
    return None


def record_short_handover(state, *, at, target, gross_floating, mark_at, sessions):
    """Use T5 at the sixth safe bar with strictly earlier upper-period support."""
    held = state.position.decision.exit_state
    if (held is None or held.pending is not None or previous.has_unresolved_protection(state)
            or state.safe_handover_run != 6 or state.first_upper is not None
            or held.last_confirmed_at != at or held.last_bar_end != mark_at
            or HIGHER.get(state.basis[2]) != target.frequency):
        return state, None, None
    bucket = first_complete_upper(target.frequency, sixth_end=mark_at, confirmed_at=at, sessions=sessions)
    if bucket is None or target.confirmed_at >= at:
        return state, None, None
    approval = HandoverApproval(f'{POLICY}:{T5}:{OWNER_SHA}', held.position_id, held.product, held.contract,
                                held.basis_frequency, target.frequency, target.bar_end, at)
    promoted, result = previous.record_short_handover(state, at=at, target=target, gross_floating=gross_floating,
                                                      mark_at=mark_at, approval=approval)
    if result.status != 'HANDOVER':
        return state, None, None
    return replace(_promote(promoted), first_upper=bucket), approval, result
