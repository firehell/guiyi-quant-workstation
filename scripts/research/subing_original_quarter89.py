"""Isolated first-low quarter reduction for a P9-handed JM long 60m basis."""
from dataclasses import asdict, replace

from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_adaptive_management47 as physical
from scripts.research import subing_original_management87 as prior
from scripts.research import subing_original_protection88 as protection

POLICY = 'subing_candidate89_jm_long60_first_low_quarter_v1'
REDUCE = 'QUARTER89_60M_FIRST_PREVIOUS_LOW_REDUCE'
ZERO = 'QUARTER89_60M_FIRST_PREVIOUS_LOW_ZERO_WHOLE_LOT'


def require(ok, reason):
    if not ok:
        raise ValueError('QUARTER89_' + reason)


def matches_handover(command, held, period, at):
    if command is None:
        return False
    approval, target = command.approval, command.target
    return ((approval.product,approval.contract,approval.position_id,approval.from_frequency,approval.to_frequency,
             approval.known_at,approval.evidence_id) ==
            (held.product,held.contract,held.position_id,'30m','60m',period.active_since,period.handover_evidence_id)
            and (target.product,target.contract,target.frequency,target.bar_end) ==
            (held.product,held.contract,'60m',approval.target_bar_end)
            and target.supports_holding is True and target.bar_end <= target.confirmed_at < approval.known_at < at)


class ManagementReplay(prior.ManagementReplay):
    """Evaluate the earlier management rules before proposing this one reduction."""

    def __init__(self, product, contract, sessions):
        super().__init__(product, contract, sessions)
        self.policy = f'{self.policy}:{POLICY}'
        self.quarter_handover = None
        self.quarter_review = None

    def completed(self, previous, current, *, gross_floating=None, upper=None, structure=None):
        self.quarter_review = None
        before = self.state
        held, period = before.exit_state, before.period
        step = super().completed(previous, current, gross_floating=gross_floating, upper=upper, structure=structure)
        proof = self.quarter_handover
        sequence = getattr(self.state, 'sixty_sequence', None)
        if (held.side != 'LONG' or current.frequency != '60m' or not period.handover_evidence_id
                or self.state.period != period or sequence is None or not sequence.prefix_proven
                or (sequence.position_id,sequence.contract,sequence.frequency,sequence.active_since) !=
                   (held.position_id,self.contract,'60m',period.active_since)
                or sequence.last_bar_end != current.end or sequence.observed_breaks != 1
                or sequence.first_at != current.end or not matches_handover(proof,held,period,current.end)
                or step['status'] != 'WAIT_EVIDENCE' or step['reasons'] != (protection.LOW,)
                or step['exit'] is not None or step['handover'] is not None or held.pending is not None
                or self.pending is not None or self.state.quantity != before.quantity):
            return step
        verdict = protection.assess_low(close=current.close,previous_low=previous.low,ema=current.ema,
                                        quantity=before.quantity,ordinal=sequence.observed_breaks)
        qty = verdict.conditional_ordinary_p3
        if qty is None or gross_floating is None:
            return step
        cross = physical.cross_point((float(previous.dif),float(previous.dea)),
                                     float(current.dif),float(current.dea))
        if (cross.cross == 'DEATH' or physical.timing.handover_duration_reason(
                completed_hours=self.completed_count, remaining_gross=gross_floating) is not None):
            return step
        reason = REDUCE if qty else ZERO
        order = None
        if qty:
            order = ExitObligation(f'{held.position_id}:{POLICY}:REDUCE:{current.end.isoformat()}',
                                   held.position_id,self.contract,'REDUCE',qty,qty,current.known_at,(reason,),
                                   (POLICY,period.handover_evidence_id,self.opening_fill.fill_id,
                                    previous.source,current.source))
            self.state = replace(self.state,exit_state=replace(self.state.exit_state,pending=order))
        self.quarter_review = dict(policy=POLICY,position_id=held.position_id,contract=self.contract,
                                   at=current.end,known_at=current.known_at,basis_since=period.active_since,
                                   quantity=before.quantity,requested=qty,reason=reason,original_reasons=step['reasons'],
                                   previous=asdict(previous),current=asdict(current),handover=asdict(proof),
                                   order=asdict(order) if order else None)
        return step | dict(status='EXIT_INTENT' if order else 'HOLD',reasons=(reason,),exit=order)


def install(run, *, candidate=prior.replay.chain.PROBE, manager_factory=ManagementReplay):
    """Attach to an empty 84 run after 87 has been installed. The caller owns account identity."""
    require(isinstance(run,prior.replay.Replay) and run.arm == candidate
            and candidate != prior.replay.chain.STRICT and candidate in run.probes
            and hasattr(run,'dif_overrides') and not hasattr(run,'quarter_reviews') and not run.book.tape
            and not run.book.fills and not run.book.positions and not run.book.pending_opens and not run.book.pending_exits
            and not run.attempts and not run.managed and not run.reviews
            and set(run.managers) == set(run.segments)
            and all(type(m) is prior.ManagementReplay for m in run.managers.values()), 'EMPTY_87_REPLAY')
    run.managers = {key:manager_factory(owner.product,owner.contract,owner.sessions)
                    for key,owner in run.managers.items()}
    run.quarter_reviews = []
    original_manage = run.manage

    def manage(minute):
        key = minute.execution.bar.physical_contract
        book, owner = run.book, run.managers[key]
        position = book.positions[key]
        if position.side != 'LONG' or owner.state.period.active_frequency != '60m':
            return original_manage(minute)
        period = book.management_period(key)
        owner.quarter_handover = book.handover_commands.get((position.position_id,period.active_since))
        try:
            result = original_manage(minute)
            if review := owner.quarter_review:
                pending = book.pending_exits.get(key)
                order = review['order']
                require((pending is None if order is None else pending is not None and asdict(pending)==order)
                        and book.positions[key].quantity==review['quantity'] and book.management_period(key)==period,
                        'REVIEW_ACCOUNT_PARITY')
                run.quarter_reviews.append(review)
            return result
        finally:
            owner.quarter_handover = owner.quarter_review = None

    run.manage = manage
    return run
