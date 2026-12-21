"""Candidate-only, receipt-bound first previous-extreme reduction after handover."""
from dataclasses import dataclass, replace
from datetime import datetime

from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_original_management71 as original

POLICY = 'subing_candidate73_jm_handover_restart_first_break_v1'
NARROW_POLICY = 'subing_candidate73_jm_handover_restart_unproven_first_break_v1'
SHORT_REASON = 'HANDOVER73_SHORT_FIRST_PREVIOUS_HIGH_REDUCE_ONE'
LONG_REASON = 'HANDOVER73_LONG_FIRST_PREVIOUS_LOW_REDUCE_ONE'
REASONS = frozenset((SHORT_REASON,LONG_REASON))
SHORT_PRIOR = frozenset((
    'S1_FIRST_CLOSE_ABOVE_PREVIOUS_HIGH','S1_SECOND_PREVIOUS_HIGH_KEEP_ONE',
    'S3_60M_CONSECUTIVE_SECOND_PREVIOUS_HIGH_REDUCE_ONE',
    'S5_30M_CONSECUTIVE_SECOND_PREVIOUS_HIGH_REDUCE_ONE',
))
LONG_PRIOR = frozenset((
    'JM_15M_FIRST_PREVIOUS_LOW','JM_HANDED_30M_FIRST_PREVIOUS_LOW',
    'B14_SEPARATED_PREVIOUS_LOW_REDUCE_ONE','B16_ONE_UNBROKEN_BAR_SECOND_PREVIOUS_LOW_REDUCE_ONE',
))
LONG_UNRESOLVED = frozenset((
    'ACTIVE_BASIS_PREVIOUS_LOW_UNCONFIRMED','FIRST_REDUCTION_ROUNDING_UNCONFIRMED',
    'FIRST_REDUCTION_RECORDED_WITHOUT_WHOLE_LOT',
))
SHORT_UNRESOLVED = 'S1_FIRST_REDUCTION_CONTEXT_OR_SIZE_UNCONFIRMED'


@dataclass(frozen=True)
class PriorReduction:
    period: datetime
    frequency: str
    intent_id: str
    fill_id: str
    known_at: datetime


class ManagementReplay(original.ManagementReplay):
    """Keep Original when it supplies an action; add one receipt-gated candidate per new basis."""

    candidate_policy = POLICY

    def __init__(self, product, contract, sessions, *, require_p9_handover=False, allow_reviewed_b16=False):
        super().__init__(product, contract, sessions, require_p9_handover=require_p9_handover,
                         allow_reviewed_b16=allow_reviewed_b16)
        self.policy = f'{self.policy}:{self.candidate_policy}'
        self._prior_reductions = ()
        self._first_break_basis = None

    def receive(self, fill):
        period = self.state.period
        pending = self.pending
        super().receive(fill)
        if fill.action in ('OPEN','CLEAR') and (fill.action=='OPEN' or not self.state.quantity):
            self._prior_reductions = ()
            self._first_break_basis = None
        elif fill.action == 'REDUCE':
            reviewed = SHORT_PRIOR if fill.side=='SHORT' else LONG_PRIOR
            if reviewed.intersection(pending.reasons):
                self._prior_reductions += (PriorReduction(period.active_since,period.active_frequency,
                                                          pending.intent_id,fill.fill_id,fill.fill_at),)

    def completed(self, previous, current, *, gross_floating=None, upper=None, structure=None):
        before, short_before = self.state, self.cursor
        result = super().completed(previous, current, gross_floating=gross_floating, upper=upper, structure=structure)
        basis, held = before.period, before.exit_state
        if (basis.active_frequency not in ('30m','60m') or not basis.handover_evidence_id
                or self.state.period != basis or self.state.exit_state.last_bar_end != current.end):
            return result
        short = held.side=='SHORT'
        if not (current.close > previous.high if short else current.close < previous.low):
            return result
        if self._first_break_basis == basis:
            return result
        self._first_break_basis = basis
        if (held.pending is not None or result['exit'] is not None or result['handover'] is not None
                or before.quantity not in (2,3) or self.opening_fill.quantity != 4
                or (current.close > current.ema if short else current.close < current.ema)):
            return result
        proof = tuple(r for r in self._prior_reductions
                      if r.period < basis.active_since and r.known_at < basis.active_since
                      and r.fill_id in before.fill_ids)
        if not proof or not self._compatible(result, short_before):
            return result
        reason = SHORT_REASON if short else LONG_REASON
        intent = ExitObligation(
            f'{held.position_id}:{self.candidate_policy}:{current.end.isoformat()}',held.position_id,self.contract,
            'REDUCE',1,1,current.known_at,(reason,),
            (self.candidate_policy,basis.handover_evidence_id,self.opening_fill.fill_id,previous.source,current.source,
             *(identity for r in proof for identity in (r.intent_id,r.fill_id))),
        )
        self.state = replace(self.state,exit_state=replace(self.state.exit_state,pending=intent))
        if short:
            # Resolve this first-break wait only. Subsequent signed rules
            # still require their own lot count, sequence and settled receipt.
            self.cursor = replace(self.cursor,position=replace(self.cursor.position,decision=self.state),
                                  first_high_intent=intent.intent_id,unresolved_high_protection=False)
        return dict(result, status='EXIT_INTENT',reasons=intent.reasons,exit=intent)

    def _compatible(self, result, short_before):
        if short_before is None:
            return len(result['reasons'])==1 and result['reasons'][0] in LONG_UNRESOLVED
        return (result['reasons']==(SHORT_UNRESOLVED,) and not short_before.first_high_seen
                and not short_before.unresolved_high_protection and not short_before.unresolved_structure)


class NarrowManagementReplay(ManagementReplay):
    """Test only a missing first-break action; preserve Original's known P3 zero-lot result."""

    candidate_policy = NARROW_POLICY

    def _compatible(self, result, short_before):
        if short_before is not None:
            return super()._compatible(result, short_before)
        return (self.state.period.active_frequency=='60m' and result['status']=='WAIT_EVIDENCE'
                and result['reasons']==('ACTIVE_BASIS_PREVIOUS_LOW_UNCONFIRMED',))
