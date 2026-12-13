"""Owner-confirmed, offline-only holding amendments B13/B14/S1/S2."""
from dataclasses import dataclass, fields, replace
from datetime import datetime
from decimal import Decimal

from . import subing_original_break_ledger as long
from . import subing_original_short_holding as short
from .indicators.subing_macd import cross_point
from .subing_original.exits import ExitObligation, change_basis
from .subing_original.holding import evaluate_handover


POLICY = 'SUBING_ORIGINAL_OWNER_HOLDING22'
OWNER_SHA256 = 'f4bc24c2df950004dd9d2b33da0a5d0c25a4f9c5021b34578a8b7787d9a7d071'
FOLLOWUP_SHA256 = '067e76eb4f9fa9d51b848cc24d6b184e7a7cdff269ae8bb2255fe1f7a07b6a1e'
S2_SHA256 = '02f6cea2c5eb24ebe2777c6abdfad7340ed77e451b0ed45667da2733787826cf'
FIRST_15M = 'JM_15M_FIRST_PREVIOUS_LOW'
LONG_GAP = 'B14_SEPARATED_PREVIOUS_LOW_REDUCE_ONE'
SHORT_FIRST = 'S1_FIRST_CLOSE_ABOVE_PREVIOUS_HIGH'
SHORT_SECOND = 'S1_SECOND_PREVIOUS_HIGH_KEEP_ONE'
SHORT_EMA = 'S1_MANAGEMENT_CLOSE_ABOVE_EMA21'
SHORT_BOX_OBSERVE = 'S2_NOT_BACK_IN_ORIGINAL_BOX_OBSERVE'
SHORT_BOX_INSIDE = 'S2_THREE_CLOSES_BACK_INSIDE_REDUCE_ONE'
SHORT_BOX_TOP = 'S2_CLOSE_ABOVE_ORIGINAL_BOX_TOP_CLEAR'
SHORT_BOTTOM = 'S2_CONFIRMED_BOTTOM_THEN_GOLDEN_REDUCE_ONE'


@dataclass(frozen=True)
class LongHoldingState(long.BreakLedgerState):
    first_15m: long.FirstReductionLedger | None = None
    sixty_sequence: long.sequence.PreviousLowSequence | None = None
    long_gap_at: datetime | None = None


def _long_state(state, first, sixty, long_gap_at):
    return LongHoldingState(**{f.name: getattr(state, f.name) for f in fields(long.BreakLedgerState)},
                            first_15m=first, sixty_sequence=sixty, long_gap_at=long_gap_at)


def _scope(state):
    held = state.exit_state
    if held is not None:
        return held.position_id, held.contract, held.basis_frequency, held.basis_since


def _settled(witness, before, tracking):
    return (
        witness is not None and witness.settled_at is not None
        and (witness.position_id, witness.contract, witness.basis_since)
        == (before.exit_state.position_id, before.contract, before.exit_state.basis_since)
        and witness.break_bar_end == tracking.first_at
        and witness.break_bar_end <= witness.ordered_at < witness.settled_at <= before.as_of
        and all(receipt.fill_id in before.fill_ids for receipt in witness.receipts)
        and not (before.opening_witness is not None
                 and any(receipt.fill_id == before.opening_witness.fill_id for receipt in witness.receipts))
    )


def _obligation(state, bar, action, quantity, reasons, *sources):
    held = state.exit_state
    return ExitObligation(f'{held.position_id}:{POLICY}:{action}:{bar.bar_end.isoformat()}',
                          held.position_id, held.contract, action, quantity, quantity, bar.confirmed_at,
                          tuple(reasons), (POLICY, OWNER_SHA256, *sources))


def _long_gap(state, decision, scope, bar, first):
    tracked = decision.state.previous_low_sequence
    latest = getattr(state, 'long_gap_at', None)
    low_only = (decision.status == 'EXIT_INTENT' and decision.exit.action == 'CLEAR'
                and any(reason in ('JM_HANDED_30M_SECOND_PREVIOUS_LOW', 'O3_SECOND_PREVIOUS_LOW')
                        for reason in decision.exit.reasons)
                and 'ACTIVE_BASIS_EMA21' not in decision.exit.reasons)
    if latest is not None and bar.bar_end > latest and low_only:
        pending = state.exit_state.pending
        held = replace(decision.state.exit_state, pending=pending)
        return replace(decision, state=replace(decision.state, exit_state=held),
                       status='EXIT_PENDING' if pending else 'WAIT_EVIDENCE',
                       reasons=pending.reasons if pending else ('B14_LATER_PREVIOUS_LOW_ACTION_UNCONFIRMED',),
                       exit=pending, handover=None)
    if (tracked is None or tracked.second_at != bar.bar_end or tracked.intervening_before_second < 4
            or decision.exit is not None and 'ACTIVE_BASIS_EMA21' in decision.exit.reasons):
        return decision
    if (not tracked.prefix_proven or not state.holding_progress.prior_low_sequence_proven
            or not _settled(first, state, tracked)
            or not first.settled_at < bar.confirmed_at or state.quantity < 2 or state.exit_state.pending is not None
            or bar.ema21 is None or not bar.close > bar.ema21):
        if low_only or decision.exit is None:
            held = replace(decision.state.exit_state, pending=state.exit_state.pending)
            return replace(decision, state=replace(decision.state, exit_state=held),
                           status='WAIT_EVIDENCE', reasons=('B14_FIRST_REDUCTION_OR_REMAINDER_UNPROVEN',),
                           exit=None, handover=None)
        return decision
    action = _obligation(state, bar, 'REDUCE', 1, (LONG_GAP,), 'B14', first.intent_id)
    held = replace(decision.state.exit_state, pending=action)
    progress = replace(decision.state.holding_progress, qualified_run=0,
                       prior_low_sequence_proven=state.holding_progress.prior_low_sequence_proven,
                       handover_blocked=scope[2] == '30m', restarted_15m=scope[2] == '15m'
                       or decision.state.holding_progress.restarted_15m)
    return replace(decision, state=replace(decision.state, exit_state=held, holding_progress=progress),
                   status='EXIT_INTENT', reasons=action.reasons, exit=action, handover=None)


def advance_jm_research(state, frame, **options):
    """Keep reviewed fills and basis changes; B14 changes the second long-gap size."""
    if options.pop('extend_15m_interval', False) is not False:
        raise ValueError('HOLDING22_B14_OWNER_POLICY_REQUIRED')
    scope = _scope(state)
    result = long.advance_jm_research(state, frame, **options)
    decision, bar = result.decision, frame.exit
    first = getattr(state, 'first_15m', None)
    sixty = getattr(state, 'sixty_sequence', None)
    long_gap_at = getattr(state, 'long_gap_at', None)
    new_scope = _scope(decision.state)
    if new_scope != scope:
        first = None
        long_gap_at = None
        sixty = (long.sequence.PreviousLowSequence(*new_scope, bool(decision.state.opening_witness))
                 if new_scope is not None and new_scope[2] == '60m' else None)
    elif scope is not None and bar is not None and scope[2] == bar.frequency:
        if scope[2] in ('15m', '30m'):
            prior = first if scope[2] == '15m' else getattr(state, 'first_30m_reduction', None)
            decision = _long_gap(state, decision, scope, bar, prior)
            if decision.status == 'EXIT_INTENT' and LONG_GAP in decision.exit.reasons:
                long_gap_at = bar.bar_end
        if (scope[2] == '15m' and first is None and decision.status == 'EXIT_INTENT'
                and decision.exit.action == 'REDUCE' and FIRST_15M in decision.exit.reasons):
            exit = decision.exit
            first = long.FirstReductionLedger(exit.position_id, exit.contract, scope[3], bar.bar_end,
                                              exit.confirmed_at, exit.intent_id, exit.quantity)
        if (scope[2] == '60m' and sixty is not None
                and decision.state.exit_state.last_bar_end == bar.bar_end and sixty.last_bar_end != bar.bar_end):
            sixty = long.sequence._update(sixty, bar)
    return replace(result, decision=replace(decision, state=_long_state(decision.state, first, sixty, long_gap_at)))


def apply_jm_research_fill(state, fill):
    first = getattr(state, 'first_15m', None)
    sixty = getattr(state, 'sixty_sequence', None)
    long_gap_at = getattr(state, 'long_gap_at', None)
    updated = long.apply_jm_research_fill(state, fill)
    if _scope(updated) != _scope(state):
        first = sixty = None
        long_gap_at = None
    if first is not None and fill.decision_id == first.intent_id:
        receipt = long.ReductionReceipt(fill.fill_id, fill.quantity, fill.fill_at)
        first = replace(first, receipts=(*first.receipts, receipt))
    return _long_state(updated, first, sixty, long_gap_at)


@dataclass(frozen=True)
class GoldenCross:
    contract: str
    frequency: str
    bar_end: datetime
    known_at: datetime
    previous_bar_end: datetime
    previous_dif: float
    previous_dea: float
    dif: float
    dea: float
    source_identity: str


@dataclass(frozen=True)
class ShortReductionReview:
    bar_end: datetime
    known_at: datetime
    reasons: tuple[str, ...]
    evidence_ids: tuple[str, ...]


@dataclass(frozen=True)
class ShortHoldingState:
    position: short.ShortPosition
    opened_quantity: int
    opening_fill_id: str
    basis: tuple[str, str, str, datetime]
    high_prefix: bool = True
    first_high_intent: str | None = None
    first_high_fills: tuple[str, ...] = ()
    first_high_seen: bool = False
    second_high_seen: bool = False
    pulled_back: bool = False
    last_close: Decimal | None = None
    candidate_bottom: short.BottomDivergence | None = None
    used_bottom_sources: frozenset[str] = frozenset()
    box_source: tuple | None = None
    box_inside_run: int = 0
    box_returned_at: datetime | None = None
    box_inside_consumed: bool = False
    unresolved_structure: tuple[ShortReductionReview, ...] = ()
    unresolved_high_protection: bool = False
    safe_handover_run: int = 0


@dataclass(frozen=True)
class ShortStep:
    state: ShortHoldingState
    status: str
    reasons: tuple[str, ...]
    exit: ExitObligation | None = None


def start_short(position, opening_fill):
    state, held = position.decision, position.decision.exit_state
    if (held is None or state.product != 'jm' or state.period.active_frequency not in ('15m', '30m', '60m')
            or opening_fill.action != 'OPEN' or opening_fill.side != 'SHORT'
            or (opening_fill.contract, opening_fill.decision_id, opening_fill.quantity, opening_fill.fill_at)
            != (state.contract, held.position_id, state.quantity, position.opened_at)
            or opening_fill.fill_id not in state.fill_ids or state.as_of != position.opened_at
            or held.last_bar_end is not None or held.pending is not None
            or state.period.active_since != position.opened_at):
        raise ValueError('HOLDING22_SHORT_OPENING_RECEIPT')
    return ShortHoldingState(position, state.quantity, opening_fill.fill_id, _scope(state))


def _cross_matches(golden, bar):
    if golden is None:
        return False
    if (not golden.source_identity.strip() or (golden.contract, golden.frequency, golden.bar_end,
            golden.known_at, golden.previous_bar_end) != (bar.contract, bar.frequency, bar.bar_end,
            bar.confirmed_at, bar.previous_bar_end)
            or cross_point((golden.previous_dif, golden.previous_dea), golden.dif, golden.dea).cross != 'GOLDEN'):
        raise ValueError('HOLDING22_GOLDEN_CROSS_SOURCE')
    return True


def _structures(state, frame, golden):
    bar = frame.bar
    current = frame.bottom_divergence
    candidate = state.candidate_bottom
    reasons, clear, reduce = [], [], []
    previous_known = frame.previous_confirmed_at
    last_known = state.position.decision.exit_state.last_confirmed_at
    if golden is not None and (not short._aware(previous_known) or bar.previous_bar_end is None
            or not bar.previous_bar_end <= previous_known <= bar.bar_end
            or last_known is not None and previous_known != last_known):
        raise ValueError('HOLDING22_GOLDEN_CROSS_SOURCE')
    if current is not None:
        if (current.confirmed_bar_end != bar.bar_end or current.confirmed_at != bar.confirmed_at
                or current.confirmed_bar_end <= state.position.opened_at
                or current.source_identity in state.used_bottom_sources
                or candidate is not None and candidate.source_identity == current.source_identity):
            raise ValueError('HOLDING22_BOTTOM_FIRST_KNOWN')
        reasons.append('S2_BOTTOM_KNOWN_WAIT_LATER_GOLDEN_CROSS')
    box, source = frame.range_reentry, state.box_source
    run, returned, inside_consumed = state.box_inside_run, state.box_returned_at, state.box_inside_consumed
    if box is not None:
        identity = (box.source_identity, box.confirmed_at, box.breakout_bar_end, box.lower, box.upper)
        if source is not None and source != identity:
            raise ValueError('HOLDING22_ORIGINAL_BOX_CHANGED')
        source = identity
        if box.lower < bar.close < box.upper:
            returned = returned or bar.bar_end
            run += 1
            if run == 3 and not inside_consumed:
                inside_consumed = True
                reduce.append(SHORT_BOX_INSIDE)
        elif bar.close <= box.lower:
            run, returned = 0, None
            reasons.append(SHORT_BOX_OBSERVE)
        else:
            run = 0
            if bar.close > box.upper:
                if returned is None:
                    reasons.append('S2_BOX_TOP_WITHOUT_PROVEN_REENTRY')
                else:
                    clear.append(SHORT_BOX_TOP)
    elif source is not None:
        run, returned = 0, None
    consumed = state.used_bottom_sources
    if _cross_matches(golden, bar) and candidate is not None and candidate.confirmed_at < bar.confirmed_at:
        consumed = consumed | {candidate.source_identity}
        if returned is not None and returned <= candidate.confirmed_bar_end:
            reduce.append(SHORT_BOTTOM)
        else:
            reasons.append('S2_BOTTOM_GOLDEN_WITHOUT_PROVEN_REENTRY')
        candidate = None
    candidate = current or candidate
    return (replace(state, candidate_bottom=candidate, used_bottom_sources=consumed,
                    box_source=source, box_inside_run=run, box_returned_at=returned,
                    box_inside_consumed=inside_consumed), tuple(clear), tuple(reduce), tuple(reasons))


def advance_short(state: ShortHoldingState, frame: short.ShortHoldingFrame, *, golden: GoldenCross | None = None):
    """Apply the known same-basis protections to a filled JM short."""
    position, bar = state.position, frame.bar
    decision, held = position.decision, position.decision.exit_state
    reduction_ids = set(state.first_high_fills)
    if (held is not None and _scope(decision) != state.basis or state.opening_fill_id not in decision.fill_ids
            or not reduction_ids <= decision.fill_ids or state.opening_fill_id in reduction_ids
            or len(reduction_ids) != len(state.first_high_fills)
            or state.first_high_fills and (not state.first_high_seen or not state.first_high_intent)):
        raise ValueError('HOLDING22_SHORT_RESTORE_RECEIPTS')
    pending = held.pending if held is not None else None
    # Current known CLEAR can replace an unpaid REDUCE. The temporary evaluation
    # compares both actions before the account accepts any replacement.
    checking = position
    if pending is not None and pending.action == 'REDUCE':
        checking = replace(position, decision=replace(decision, exit_state=replace(held, pending=None)))
    baseline = short.advance_short_holding(checking, frame)
    accepted = held is not None and frame.coverage_ok and bar.frequency == held.basis_frequency and bar.bar_end > held.basis_since
    if not accepted or pending is not None and pending.action == 'CLEAR':
        updated = baseline.position
        if pending is not None and baseline.exit is None:
            updated = replace(updated, decision=replace(updated.decision,
                              exit_state=replace(updated.decision.exit_state, pending=pending)))
        candidate = replace(state, position=updated)
        if held is not None and bar.frequency == held.basis_frequency and not frame.coverage_ok:
            candidate = replace(candidate, high_prefix=False, safe_handover_run=0,
                                candidate_bottom=None, box_inside_run=0, box_returned_at=None)
        if pending:
            return ShortStep(candidate, 'EXIT_PENDING', pending.reasons, pending)
        if held is not None and (state.unresolved_high_protection or state.unresolved_structure):
            reasons = tuple(reason for exists, reason in (
                (state.unresolved_high_protection, 'S1_EARLIER_PREVIOUS_HIGH_ACTION_UNRESOLVED'),
                (state.unresolved_structure, 'S2_EARLIER_REDUCTION_AWAITS_RECONCILIATION'),
            ) if exists)
            return ShortStep(candidate, 'WAIT_EVIDENCE', reasons)
        return ShortStep(candidate, baseline.status, baseline.reasons)
    updated, structure_clear, structure_reduce, shape = _structures(state, frame, golden)
    independent_clear = list(structure_clear)
    if baseline.exit is not None:
        independent_clear.extend(baseline.exit.reasons)
    if bar.ema21 is not None and bar.close > bar.ema21:
        independent_clear.append(SHORT_EMA)
    action = None
    reasons = list(shape)
    structure_sources = () if not (structure_clear or structure_reduce) else (
        'S2', S2_SHA256, updated.box_source[0],
        *(tuple(sorted(updated.used_bottom_sources - state.used_bottom_sources)) + (golden.source_identity,)
          if SHORT_BOTTOM in structure_reduce else ()),
    )
    high_known = not any(fact == 'PREVIOUS_HIGH_INPUT_UNPROVEN' for fact in baseline.observations)
    high_prefix = state.high_prefix and high_known
    above = high_known and bar.close > bar.previous_high
    first_seen, second_seen, first_id = state.first_high_seen, state.second_high_seen, state.first_high_intent
    pulled_back = state.pulled_back or (
        first_seen and high_known and not above and state.last_close is not None and bar.close < state.last_close
    )
    if independent_clear:
        evidence = baseline.exit.evidence_ids if baseline.exit is not None else ()
        action = _obligation(decision, bar, 'CLEAR', decision.quantity, (*independent_clear, *structure_reduce),
                             *evidence, *structure_sources)
    elif above and high_prefix and not first_seen:
        first_seen = True
        if ((state.opened_quantity, decision.quantity) == (4, 4) and pending is None
                and bar.ema21 is not None and not state.unresolved_structure):
            action = _obligation(decision, bar, 'REDUCE', 1, (SHORT_FIRST,), 'S1')
            first_id = action.intent_id
        else:
            reasons.append('S1_FIRST_REDUCTION_CONTEXT_OR_SIZE_UNCONFIRMED')
    elif above and high_prefix and first_seen and not second_seen:
        second_seen = True
        if not pulled_back:
            reasons.append('S1_CONSECUTIVE_SECOND_HIGH_ACTION_UNCONFIRMED')
        elif pending is not None or not state.first_high_fills or state.unresolved_structure:
            reasons.append('S1_FIRST_REDUCTION_NOT_SETTLED')
        elif (state.opened_quantity, decision.quantity) == (4, 3):
            action = _obligation(decision, bar, 'REDUCE', 2, (SHORT_SECOND,), 'S1', FOLLOWUP_SHA256,
                                 state.first_high_intent)
        else:
            reasons.append('S1_SECOND_HIGH_REMAINING_SIZE_UNCONFIRMED')
    elif above and not high_prefix:
        reasons.append('S1_PREVIOUS_HIGH_PREFIX_UNPROVEN')
    unresolved = state.unresolved_high_protection or (above and not independent_clear
                 and (not high_prefix or action is None and (first_seen or second_seen)))
    if structure_reduce and not independent_clear:
        if action is not None:
            action = replace(action, reasons=(*action.reasons, *structure_reduce),
                             evidence_ids=(*action.evidence_ids, *structure_sources))
        elif pending is not None or bar.ema21 is None or updated.unresolved_structure:
            review = ShortReductionReview(bar.bar_end, bar.confirmed_at, structure_reduce, structure_sources)
            updated = replace(updated, unresolved_structure=(*updated.unresolved_structure, review))
            reasons.extend((*structure_reduce, 'S2_REDUCTION_REQUIRES_EXISTING_EXIT_OR_EMA_RECONCILIATION'))
        else:
            action = _obligation(decision, bar, 'REDUCE', 1, structure_reduce, *structure_sources)
    if (pending is None and action is None and high_known and bar.ema21 is not None and not above
            and not (set(shape) - {SHORT_BOX_OBSERVE}) and not unresolved and updated.candidate_bottom is None
            and updated.box_returned_at is None and not updated.unresolved_structure):
        safe_run = state.safe_handover_run + 1
        if safe_run == 6:
            reasons.append('S2_SIX_SHORT_BARS_CHECK_HIGHER_HANDOVER_CLOCK')
    else:
        safe_run = 0
    next_pending = action or pending
    new_held = replace(baseline.position.decision.exit_state, pending=next_pending)
    new_position = replace(baseline.position, decision=replace(baseline.position.decision, exit_state=new_held))
    updated = replace(updated, position=new_position, first_high_intent=first_id, first_high_seen=first_seen,
                      second_high_seen=second_seen, pulled_back=pulled_back, high_prefix=high_prefix,
                      last_close=bar.close, safe_handover_run=safe_run, unresolved_high_protection=unresolved)
    if next_pending:
        return ShortStep(updated, 'EXIT_INTENT' if action else 'EXIT_PENDING',
                         tuple(dict.fromkeys((*next_pending.reasons, *reasons))), next_pending)
    if unresolved and not any(reason.startswith('S1_') for reason in reasons):
        reasons.append('S1_EARLIER_PREVIOUS_HIGH_ACTION_UNRESOLVED')
    if updated.unresolved_structure and not any(reason.startswith('S2_REDUCTION_') for reason in reasons):
        reasons.append('S2_EARLIER_REDUCTION_AWAITS_RECONCILIATION')
    if not high_known:
        reasons.append('S1_PREVIOUS_HIGH_INPUT_UNPROVEN')
    if bar.ema21 is None:
        reasons.append('S1_MANAGEMENT_EMA21_MISSING')
    status = 'OBSERVE' if reasons == [SHORT_BOX_OBSERVE] else 'WAIT_EVIDENCE' if reasons else 'HOLD'
    return ShortStep(updated, status, tuple(reasons))


def apply_short_fill(state: ShortHoldingState, fill):
    updated = short.apply_short_fill(state.position, fill)
    first = (state.first_high_fills + (fill.fill_id,) if fill.decision_id == state.first_high_intent
             else state.first_high_fills)
    return replace(state, position=updated, first_high_fills=first)


def record_short_handover(state: ShortHoldingState, *, at, target, gross_floating, mark_at, approval):
    """Use an independently approved transfer, keeping autonomous clock selection pending."""
    position = state.position
    decision, held = position.decision, position.decision.exit_state
    if (held is None or _scope(decision) != state.basis or decision.as_of != at
            or state.safe_handover_run < 6 or approval is None or mark_at is None
            or not short._aware(mark_at) or not target.bar_end <= mark_at <= at):
        raise ValueError('HOLDING22_SHORT_HANDOVER_EVIDENCE')
    result = evaluate_handover(decision.period, position_id=held.position_id,
                               product=decision.product, contract=decision.contract, at=at,
                               target=target, gross_floating=gross_floating, approval=approval,
                               earlier_exit_due=held.pending is not None)
    if result.status != 'HANDOVER' or result.period.active_frequency not in ('30m', '60m'):
        return state, result
    updated = replace(decision, period=result.period, exit_state=change_basis(held, target.frequency, at))
    return (ShortHoldingState(replace(position, decision=updated), state.opened_quantity,
                              state.opening_fill_id, _scope(updated)), result)
