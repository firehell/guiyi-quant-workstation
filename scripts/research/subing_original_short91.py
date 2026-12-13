"""Two isolated size hypotheses for a receipted short after P9 handover."""
from copy import copy
from dataclasses import asdict, replace

from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_adaptive_management47 as physical
from scripts.research import subing_original_quarter89 as previous
from scripts.research.subing_original_receipts72 import FIRST as FIRST_WAIT

POLICY = 'subing_candidate91_jm_short_new_basis_first_high_v2'
ZERO = 'SHORT91_OLD_S1_FIRST_HIGH_ZERO_WHOLE_LOT'
REDUCE = 'SHORT91_OLD_S1_FIRST_HIGH_REDUCE_ONE'
ARMS = ('zero','one')
PARENT_FREQUENCY = {'30m':'15m','60m':'30m'}
TICK = physical.management_clock.TICK


def require(ok, reason):
    if not ok:
        raise ValueError('SHORT91_' + reason)


def matches_handover(command, held, period, at):
    if command is None:
        return False
    approval, target = command.approval, command.target
    return ((approval.product,approval.contract,approval.position_id,approval.from_frequency,approval.to_frequency,
             approval.known_at,approval.evidence_id) ==
            ('jm',held.contract,held.position_id,PARENT_FREQUENCY.get(period.active_frequency),period.active_frequency,
             period.active_since,period.handover_evidence_id)
            and (target.product,target.contract,target.frequency,target.bar_end) ==
            ('jm',held.contract,period.active_frequency,approval.target_bar_end)
            and target.supports_holding is True and target.bar_end <= target.confirmed_at < approval.known_at-TICK < at)


def has_unique_prior_s1(witness, opened, state, active_since, earlier_fill_ids):
    """The inherited receipt tracker only records actual S1 first-reduction fills."""
    if witness is None or opened is None or len(witness.receipts)!=1:
        return False
    fill_id, filled, quantity = witness.receipts[0]
    held = state.exit_state
    return (opened.quantity==4 and state.quantity==3 and quantity==1 and opened.side=='SHORT'
            and witness.basis[:2]==(held.position_id,held.contract) and opened.fill_id!=fill_id
            and state.fill_ids-earlier_fill_ids=={opened.fill_id,fill_id}
            and witness.basis[2] in ('15m','30m') and witness.basis[3]<witness.confirmed_at<filled<active_since)


class ManagementReplay(previous.ManagementReplay):
    """Run 89 first and alter its single, fully scoped S1 wait."""

    def __init__(self, product, contract, sessions, arm):
        require(arm in ARMS,'ARM')
        super().__init__(product,contract,sessions)
        self.policy = f'{self.policy}:{POLICY}:{arm}'
        self.short_arm = arm
        self.short_handover = self.short_minute = self.short_review = None
        self.earlier_fill_ids = frozenset()

    def receive(self, fill):
        earlier = self.state.fill_ids
        super().receive(fill)
        if fill.action=='OPEN':
            self.earlier_fill_ids = earlier

    def completed(self, previous_bar, current, *, gross_floating=None, upper=None, structure=None):
        self.short_review = None
        before, cursor = self.state, self.cursor
        held, period = before.exit_state, before.period
        step = super().completed(previous_bar,current,gross_floating=gross_floating,upper=upper,structure=structure)
        proof = self.short_handover
        minute = self.short_minute
        if (held.side!='SHORT' or current.frequency not in PARENT_FREQUENCY or not period.handover_evidence_id
                or cursor is None or cursor.opened_quantity!=4 or not cursor.high_prefix or cursor.first_high_seen
                or cursor.first_high_intent is not None or cursor.first_high_fills or cursor.unresolved_high_protection
                or cursor.unresolved_structure or held.pending is not None or self.state.period!=period
                or step['status']!='WAIT_EVIDENCE' or step['reasons']!=(FIRST_WAIT,) or step['exit'] is not None
                or step['handover'] is not None or self.pending is not None or self.cursor.unresolved_structure
                or not self.cursor.first_high_seen or not self.cursor.high_prefix or not self.cursor.unresolved_high_protection
                or self.state.exit_state.last_bar_end!=current.end or self.state.exit_state.last_confirmed_at!=current.known_at
                or not previous_bar.high<current.close<=current.ema or minute is None
                or not matches_handover(proof,held,period,current.end)
                or not has_unique_prior_s1(self._s1_first,self.opening_fill,before,period.active_since,self.earlier_fill_ids)):
            return step
        cross = physical.cross_point((float(previous_bar.dif),float(previous_bar.dea)),
                                     float(current.dif),float(current.dea))
        require((minute.execution.bar.physical_contract,minute.execution.bar.bar_end,minute.execution.bar.close)==
                (current.contract,current.end,current.close),'SAME_MANAGER_MINUTE')
        # The native account consumes this minute once. Probe only a detached manager's time check.
        if cross.cross=='GOLDEN' or copy(self).minute_mark(minute) is not None:
            return step
        qty = before.quantity//4 if self.short_arm=='zero' else 1
        reason = REDUCE if qty else ZERO
        order = None
        receipt = self._s1_first
        if qty:
            order = ExitObligation(f'{held.position_id}:{POLICY}:{self.short_arm}:REDUCE:{current.end.isoformat()}',
                                   held.position_id,self.contract,'REDUCE',qty,qty,current.known_at,(reason,),
                                   (POLICY,period.handover_evidence_id,receipt.intent,receipt.receipts[0][0],
                                    previous_bar.source,current.source))
            self.state = replace(self.state,exit_state=replace(self.state.exit_state,pending=order))
        # This branch settles the decision on the first observed break. It never credits a native S1 receipt.
        self.cursor = replace(self.cursor,unresolved_high_protection=False,
                              position=replace(self.cursor.position,decision=self.state))
        self.short_review = dict(policy=POLICY,arm=self.short_arm,position_id=held.position_id,contract=self.contract,
                                 at=current.end,known_at=current.known_at,frequency=current.frequency,
                                 basis_since=period.active_since,quantity=before.quantity,requested=qty,
                                 reason=reason,original_reasons=step['reasons'],previous=asdict(previous_bar),
                                 current=asdict(current),handover=asdict(proof),prior_s1=asdict(receipt),
                                 order=asdict(order) if order else None)
        return step | dict(status='EXIT_INTENT' if order else 'HOLD',reasons=(reason,),exit=order)


def install(run, arm):
    """Attach after quarter89 on a pristine replay. The caller owns run policy and account ID."""
    require(arm in ARMS,'ARM')
    require(isinstance(run,previous.prior.replay.Replay) and run.arm==previous.prior.replay.chain.PROBE
            and hasattr(run,'quarter_reviews') and not hasattr(run,'short_reviews') and not run.book.tape
            and not run.book.fills and not run.book.positions and not run.book.pending_opens and not run.book.pending_exits
            and not run.attempts and not run.managed and not run.reviews and set(run.managers)==set(run.segments)
            and all(type(m) is previous.ManagementReplay for m in run.managers.values()),'EMPTY_89_REPLAY')
    run.managers = {key:ManagementReplay(owner.product,owner.contract,owner.sessions,arm)
                    for key,owner in run.managers.items()}
    run.short_reviews = []
    original_manage = run.manage

    def manage(minute):
        key = minute.execution.bar.physical_contract
        book, owner = run.book, run.managers[key]
        position = book.positions[key]
        if position.side!='SHORT' or owner.state.period.active_frequency not in PARENT_FREQUENCY:
            return original_manage(minute)
        period = book.management_period(key)
        owner.short_handover = book.handover_commands.get((position.position_id,period.active_since))
        owner.short_minute = minute
        try:
            result = original_manage(minute)
            if review := owner.short_review:
                pending = book.pending_exits.get(key)
                order = review['order']
                require((pending is None if order is None else pending is not None and asdict(pending)==order)
                        and book.positions[key].quantity==review['quantity'] and book.management_period(key)==period,
                        'REVIEW_ACCOUNT_PARITY')
                run.short_reviews.append(review)
            return result
        finally:
            owner.short_handover = owner.short_minute = owner.short_review = None

    run.manage = manage
    return run
