"""Offline owner review 12: same-position exits and completed MACD cross reads."""

from dataclasses import dataclass, fields, replace
from datetime import datetime

from . import subing_original_holding27 as short27
from .indicators.subing_macd import cross_point
from .subing_original_holding22 import GoldenCross


POLICY = 'subing_original_holding28'
OWNER_SHA = '207f744004685dc796a3d63ef70d2bbe8395236c00b702e6a756abac198d8f40'
S5_SECOND = 'S5_30M_CONSECUTIVE_SECOND_PREVIOUS_HIGH_REDUCE_ONE'
S5_THIRD = 'S5_30M_THIRD_PREVIOUS_HIGH_CLEAR_LAST_TWO'
S5_UNSETTLED = 'S5_THIRD_PREVIOUS_HIGH_REMAINDER_UNPROVEN'
B15_CLEAR = 'B15_THREE_UNBROKEN_COMPLETED_BARS_SECOND_PREVIOUS_LOW_CLEAR'
B15_WAIT = 'B15_ONE_BAR_OR_EMA_TOUCH_ACTION_UNCONFIRMED'
B15_UNSETTLED = 'B15_THREE_BAR_FIRST_REDUCTION_UNPROVEN'
DIVERGENCE = 'OWNER_REVIEW12_FAR_ADVERSE_MACD_CROSS'
FAR_UNKNOWN = 'OWNER_REVIEW12_ADVERSE_CROSS_DISTANCE_UNCONFIRMED'
KEEP_EXIT = 'OWNER_REVIEW12_KEEP_SINGLE_EXIT'
WAIT_LAST = 'A20_LAST_LOT_WAIT_MANAGING_EMA'
long22 = short27.old


@dataclass(frozen=True)
class CrossReading:
    kind: str
    height: float
    status: str
    source_identity: str


@dataclass(frozen=True)
class FarCrossEvidence:
    cross: GoldenCross
    height: float
    position_side: str
    reviewed_at: datetime
    owner_source: str


def adverse_cross(given, bar, side, *, previous_confirmed_at, active_last, far_evidence=None):
    """Read the intersection at confirmation time, without presupposing any far boundary.

    A historical owner's confirmation can label this exact intersection in
    the study. The general A20 decision uses the completed bar independently.
    """
    if given is None:
        if far_evidence is not None:
            raise ValueError('HOLDING28_FAR_EVIDENCE_WITHOUT_CROSS')
        return None
    if (side not in ('LONG', 'SHORT') or not given.source_identity.strip()
            or (given.contract, given.frequency, given.bar_end, given.known_at, given.previous_bar_end)
            != (bar.contract, bar.frequency, bar.bar_end, bar.confirmed_at, bar.previous_bar_end)
            or bar.previous_bar_end is None or previous_confirmed_at is None
            or not bar.previous_bar_end <= previous_confirmed_at <= bar.bar_end
            or active_last is not None and previous_confirmed_at != active_last):
        raise ValueError('HOLDING28_CROSS_SOURCE')
    point = cross_point((given.previous_dif, given.previous_dea), given.dif, given.dea)
    if point.cross != ('DEATH' if side == 'LONG' else 'GOLDEN'):
        raise ValueError('HOLDING28_CROSS_DIRECTION')
    far_side = point.height > 0 if side == 'LONG' else point.height < 0
    if far_evidence is not None:
        if (not isinstance(far_evidence, FarCrossEvidence) or far_evidence.cross != given
                or far_evidence.height != point.height or far_evidence.position_side != side
                or far_evidence.reviewed_at.utcoffset() is None or far_evidence.reviewed_at < given.known_at
                or not far_evidence.owner_source.strip()):
            raise ValueError('HOLDING28_FAR_EVIDENCE_IDENTITY')
        if not far_side:
            raise ValueError('HOLDING28_FAR_EVIDENCE_SIDE')
    status = DIVERGENCE if far_evidence is not None else FAR_UNKNOWN if far_side else 'ORDINARY_REVERSE_CROSS'
    return CrossReading(point.cross, point.height, status, given.source_identity)


@dataclass(frozen=True)
class ShortHoldingState(short27.ShortHoldingState):
    s5_second: short27.SecondReduction | None = None


def _promote(state):
    return ShortHoldingState(**{field.name: getattr(state, field.name)
                                for field in fields(short27.ShortHoldingState)})


def start_short(position, opening_fill):
    return _promote(short27.start_short(position, opening_fill))


def apply_short_fill(state, fill):
    updated = short27.apply_short_fill(state, fill)
    second = state.s5_second
    if second is not None and fill.decision_id == second.intent_id:
        second = replace(second, receipts=(*second.receipts, (fill.fill_id, fill.fill_at, fill.quantity)))
    return replace(updated, s5_second=second)


def record_short_handover(state, **evidence):
    updated, approval, result = short27.record_short_handover(state, **evidence)
    return (_promote(updated) if result is not None else state), approval, result


def _obligation(decision, bar, action, quantity, reasons, sources):
    old = long22._obligation(decision, bar, action, quantity, reasons, *sources)
    return replace(old, intent_id=f'{old.position_id}:{POLICY}:{action}:{bar.bar_end.isoformat()}',
                   evidence_ids=tuple(dict.fromkeys((POLICY, OWNER_SHA, *sources))))


def _short_exit(step, frame, action, quantity, reasons, sources):
    decision = step.state.position.decision
    obligation = _obligation(decision, frame.bar, action, quantity, reasons, sources)
    decision = replace(decision, exit_state=replace(decision.exit_state, pending=obligation))
    state = replace(step.state, position=replace(step.state.position, decision=decision), safe_handover_run=0)
    return long22.ShortStep(state, 'EXIT_INTENT', obligation.reasons, obligation)


def _s5_receipt(state, bar):
    second, decision = state.s5_second, state.position.decision
    if second is None or second.requested != 1 or len(second.receipts) != 1:
        return None
    fill_id, at, quantity = second.receipts[0]
    if (type(quantity) is int and quantity == 1 and second.confirmed_at < at < bar.confirmed_at
            and fill_id in decision.fill_ids and fill_id not in (state.opening_fill_id, *state.first_high_fills)):
        return fill_id
    return None


def advance_short(state, frame, *, adverse_macd=None, far_evidence=None):
    """S5 and a single adverse-cross reduction on the managing period."""
    bar = frame.bar
    before = state.position.decision
    held = before.exit_state
    # The historical pivot marker is a shape annotation. Keep S2 box rules
    # separate and supply completed MACD geometry through the explicit input.
    state = replace(state, candidate_bottom=None)
    step = short27.advance_short(state, replace(frame, bottom_divergence=None))
    checked = step.state.position.decision.exit_state
    if (held is None or checked is None or not frame.coverage_ok or bar.frequency != state.basis[2]
            or checked.last_bar_end != bar.bar_end or held.last_bar_end == bar.bar_end):
        return step
    last = held.last_confirmed_at if state.first_upper is None else frame.previous_confirmed_at
    cross = adverse_cross(adverse_macd, bar, 'SHORT', previous_confirmed_at=frame.previous_confirmed_at,
                          active_last=last, far_evidence=far_evidence)
    stronger = step.exit is not None and step.exit.action == 'CLEAR'
    if bar.frequency == '30m' and state.opened_quantity == 4 and not stronger:
        if (state.last_above_high and not state.pulled_back and not state.second_high_seen
                and step.state.second_high_seen and step.state.last_above_high and held.pending is None
                and len(state.first_high_fills) == 1 and before.quantity == 3 and bar.ema21 is not None
                and not short27.previous.has_unresolved_protection(state)
                and 'S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED' in step.reasons):
            same_bar = tuple(review for review in step.state.unresolved_structure
                             if review.bar_end == bar.bar_end)
            reasons = tuple(dict.fromkeys((S5_SECOND, *(reason for review in same_bar for reason in review.reasons))))
            sources = (state.first_high_intent, *state.first_high_fills,
                       *(source for review in same_bar for source in review.evidence_ids))
            step = _short_exit(replace(step, state=replace(
                step.state, unresolved_high_protection=False,
                unresolved_structure=state.unresolved_structure)), frame, 'REDUCE', 1, reasons, sources)
            second = short27.SecondReduction(step.exit.intent_id, step.exit.confirmed_at, 1)
            step = replace(step, state=replace(step.state, s5_second=second))
        elif state.s5_second is not None and step.state.third_observed and not state.third_observed:
            fill_id = _s5_receipt(state, bar)
            if (held.pending is None and fill_id and before.quantity == 2 and bar.ema21 is not None
                    and not short27.previous.has_unresolved_protection(state)):
                step = _short_exit(replace(step, state=replace(step.state, unresolved_high_protection=False)),
                                   frame, 'CLEAR', 2, (S5_THIRD,), (state.s5_second.intent_id, fill_id))
            else:
                step = replace(step, status='EXIT_PENDING' if held.pending else 'WAIT_EVIDENCE',
                               exit=held.pending, reasons=(*step.reasons, S5_UNSETTLED))
                next_position = step.state.position
                next_held = replace(next_position.decision.exit_state, pending=held.pending)
                step = replace(step, state=replace(step.state, position=replace(
                    next_position, decision=replace(next_position.decision, exit_state=next_held)),
                    safe_handover_run=0))
    if cross is None:
        return step
    label = (cross.status,) if cross.status != 'ORDINARY_REVERSE_CROSS' else ()
    if held.pending is not None or step.exit is not None:
        return replace(step, reasons=(*step.reasons, *label, KEEP_EXIT))
    if before.quantity == 1:
        return replace(step, reasons=(*step.reasons, *label, WAIT_LAST), status='WAIT_EVIDENCE',
                       state=replace(step.state, safe_handover_run=0))
    if short27.previous.has_unresolved_protection(step.state) or bar.ema21 is None:
        review = long22.ShortReductionReview(bar.bar_end, bar.confirmed_at, (short27.A20,),
                                             (POLICY, cross.source_identity, *((far_evidence.owner_source,) if far_evidence else ())))
        return replace(step, status='WAIT_EVIDENCE', reasons=(*step.reasons, *label, short27.PENDING_A20),
                       state=replace(step.state, safe_handover_run=0,
                                     unresolved_structure=(*step.state.unresolved_structure, review)))
    result = _short_exit(step, frame, 'REDUCE', 1, (short27.A20, *((DIVERGENCE,) if far_evidence else ())),
                         (cross.source_identity, *((far_evidence.owner_source,) if far_evidence else ())))
    return replace(result, reasons=tuple(dict.fromkeys((*result.reasons, *label))))


apply_jm_research_fill = long22.apply_jm_research_fill
_SECOND_LOW = frozenset(('JM_HANDED_30M_SECOND_PREVIOUS_LOW', 'O3_SECOND_PREVIOUS_LOW'))


def _long_decision(step, *, pending, status, reasons):
    held = replace(step.state.exit_state, pending=pending)
    progress = replace(step.state.holding_progress, qualified_run=0, handover_blocked=True)
    return replace(step, state=replace(step.state, exit_state=held, holding_progress=progress),
                   status=status, reasons=reasons, exit=pending, handover=None)


def advance_jm_research(state, frame, *, adverse_macd=None, previous_confirmed_at=None, far_evidence=None, **options):
    """Confirm B15's three intervening bars and keep open questions observable."""
    bar, held = frame.exit, state.exit_state
    if options.pop('top_divergence', None) is not None:
        raise ValueError('HOLDING28_PIVOT_SHAPE_NOT_MACD_DIVERGENCE')
    point = options.get('structure_point')
    if point is not None:
        options['structure_point'] = replace(point, newly_confirmed_top=None, later_death_top=None)
    if held is None or bar is None or held.basis_frequency != bar.frequency:
        return long22.advance_jm_research(state, frame, **options)
    progress = state.holding_progress
    cross = adverse_cross(adverse_macd, bar, 'LONG', previous_confirmed_at=previous_confirmed_at,
                          active_last=held.last_confirmed_at, far_evidence=far_evidence)
    state = replace(state, holding_progress=replace(progress, top_divergence=None,
                                                    qualified_run=0 if cross else progress.qualified_run))
    frame = replace(frame, exit=replace(bar, divergence=None))
    result = long22.advance_jm_research(state, frame, **options)
    step = result.decision
    tracked = getattr(step.state, 'previous_low_sequence', None)
    if (step.state.exit_state is None or step.state.exit_state.last_bar_end != bar.bar_end
            or bar.bar_end == held.last_bar_end):
        return result
    strong = step.exit is not None and step.exit.action == 'CLEAR' and 'ACTIVE_BASIS_EMA21' in step.exit.reasons
    if (not strong and tracked is not None and tracked.second_at == bar.bar_end
            and (tracked.intervening_before_second in (1, 3) or bar.close == bar.ema21)):
        old_pending = held.pending
        existing_clear = old_pending is not None and old_pending.action == 'CLEAR'
        if existing_clear:
            return result
        first = state.first_15m if bar.frequency == '15m' else state.first_30m_reduction
        known = (tracked.prefix_proven and progress.prior_low_sequence_proven and bar.ema21 is not None
                 and bar.close > bar.ema21 and state.quantity == 3 and old_pending is None
                 and long22._settled(first, state, tracked) and first.settled_at < bar.confirmed_at)
        if tracked.intervening_before_second == 3 and known:
            reasons = (B15_CLEAR, *(reason for reason in step.reasons if reason in _SECOND_LOW))
            action = _obligation(state, bar, 'CLEAR', state.quantity, reasons,
                                 (first.intent_id, *(receipt.fill_id for receipt in first.receipts)))
            step = _long_decision(step, pending=action, status='EXIT_INTENT', reasons=action.reasons)
        else:
            reason = B15_WAIT if tracked.intervening_before_second == 1 or bar.close == bar.ema21 else B15_UNSETTLED
            step = _long_decision(step, pending=old_pending, status='EXIT_PENDING' if old_pending else 'WAIT_EVIDENCE',
                                  reasons=(*old_pending.reasons, reason) if old_pending else (reason,))
    if cross is not None:
        label = (cross.status,) if cross.status != 'ORDINARY_REVERSE_CROSS' else ()
        if step.exit is not None or held.pending is not None:
            step = replace(step, reasons=(*step.reasons, *label, KEEP_EXIT))
        elif set(step.reasons) & {B15_WAIT, B15_UNSETTLED} or bar.ema21 is None:
            step = replace(step, reasons=(*step.reasons, *label, short27.PENDING_A20))
        elif state.quantity == 1:
            step = _long_decision(step, pending=None, status='WAIT_EVIDENCE', reasons=(*step.reasons, *label, WAIT_LAST))
        else:
            reasons = (short27.A20, *((DIVERGENCE,) if far_evidence else ()))
            action = _obligation(state, bar, 'REDUCE', 1, reasons,
                                 (cross.source_identity, *((far_evidence.owner_source,) if far_evidence else ())))
            step = _long_decision(step, pending=action, status='EXIT_INTENT',
                                  reasons=tuple(dict.fromkeys((*action.reasons, *label))))
    return replace(result, decision=step)
