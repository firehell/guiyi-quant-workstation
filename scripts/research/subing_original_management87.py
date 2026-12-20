"""Isolated replay variant removing only the short S2 upper DIF veto."""
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from decimal import Decimal

from guiyi_quant.subing_original.holding import HoldingObservation
from guiyi_quant.subing_original_holding27 import first_complete_upper
from scripts.research.subing_adaptive_management47 import CompletedBar, PhysicalEvidence
from scripts.research import subing_original_management84 as original
from scripts.research import subing_original_replay84 as replay

POLICY = 'subing_candidate87_jm_s2_handover_without_upper_dif_v1'
S2 = 'S2_SIX_SHORT_BARS_CHECK_HIGHER_HANDOVER_CLOCK'
HIGHER = {'15m': '30m', '30m': '60m'}


def require(ok, reason):
    if not ok:
        raise ValueError('MANAGEMENT87_' + reason)


@dataclass(frozen=True, slots=True)
class DifReview:
    original: HoldingObservation
    upper: CompletedBar
    previous: CompletedBar
    active: str
    at: datetime

    @property
    def target(self):
        return replace(self.original, supports_holding=True)


def review_upper(market, manager, frequency, at, side, *, gross_floating):
    """Bind the veto to the real, strictly earlier upper factors at an S2 clock."""
    cursor = manager.cursor
    target_frequency = HIGHER.get(frequency)
    if (side != 'SHORT' or gross_floating is None or gross_floating <= 0
            or target_frequency is None or cursor is None or cursor.safe_handover_run != 5
            or cursor.first_upper is not None or manager.pending is not None or cursor.unresolved_high_protection
            or cursor.unresolved_structure or manager.state.period.active_frequency != frequency):
        return None
    observed = market.upper(frequency, at, side)
    if observed is None or observed.supports_holding is not False:
        return None
    require((observed.product, observed.contract, observed.frequency) ==
            (manager.product, manager.contract, target_frequency), 'UPPER_IDENTITY')
    if not manager.state.period.active_since < observed.bar_end <= observed.confirmed_at < at:
        return None
    pair = market.pair(target_frequency, observed.bar_end, owned=False)
    require(pair is not None, 'UPPER_FACTS')
    previous, current = pair
    require((current.product, current.contract, current.frequency) ==
            (observed.product, observed.contract, target_frequency) and
            (previous.product, previous.contract, previous.frequency) ==
            (current.product, current.contract, current.frequency) and
            previous.end <= previous.known_at < current.end == observed.bar_end <=
            current.known_at == observed.confirmed_at < at and bool(previous.source and current.source), 'UPPER_PREFIX')
    if not (current.close < current.ema < previous.ema and current.dif >= current.dea):
        return None
    return DifReview(observed, current, previous, frequency, at)


class ManagementReplay(original.ManagementReplay):
    """Use the original S2 cursor and schedule, marking any promoted candidate receipt."""

    def __init__(self, product, contract, sessions):
        super().__init__(product, contract, sessions, require_p9_handover=True)
        self.policy = f'{self.policy}:{POLICY}'
        self.dif_review = None
        self.dif_receipt = None

    def completed(self, previous, current, *, gross_floating=None, upper=None, structure=None):
        review = self.dif_review
        if review is not None:
            require((current.frequency, current.end, upper) == (review.active, review.at, review.target),
                    'DIF_REVIEW_SCOPE')
        step = super().completed(previous, current, gross_floating=gross_floating, upper=upper, structure=structure)
        if review is None or step['handover'] is None:
            return step
        period = step['handover']
        bucket = first_complete_upper(review.target.frequency, sixth_end=current.end, confirmed_at=current.known_at,
                                      sessions=self.sessions)
        require(S2 in step['reasons'] and step['exit'] is None and self.pending is None and gross_floating > Decimal(0)
                and period.active_frequency == review.target.frequency and period.active_since == current.known_at
                and bucket is not None and self.cursor.first_upper == bucket, 'NATIVE_S2_HANDOVER')
        origin = period.handover_evidence_id
        identity = replay.digest((POLICY, origin, current.source, review.upper.source, review.previous.source,
                                  review.at, self.state.exit_state.position_id))
        period = replace(period, handover_evidence_id=f'{POLICY}:{identity}')
        self.state = replace(self.state, period=period)
        self.cursor = replace(self.cursor, position=replace(self.cursor.position, decision=self.state))
        self.dif_receipt = dict(policy=POLICY, candidate_approval=period.handover_evidence_id,
                                original_approval_basis=origin, original_upper=asdict(review.original),
                                candidate_upper=asdict(review.target), upper=asdict(review.upper),
                                upper_predecessor=asdict(review.previous), manager_bar=asdict(current),
                                position_id=self.state.exit_state.position_id, remaining=self.state.quantity,
                                gross_floating=gross_floating, first_complete_upper=asdict(bucket))
        return step | dict(handover=period)


@dataclass(frozen=True, slots=True)
class UpperView:
    market: PhysicalEvidence
    review: DifReview

    def pair(self, *args, **kwargs):
        return self.market.pair(*args, **kwargs)

    def upper(self, frequency, at, side):
        require((frequency, at, side) == (self.review.active, self.review.at, 'SHORT'), 'UPPER_VIEW_SCOPE')
        return self.review.target


def install(run, *, candidate=replay.chain.PROBE):
    """Install exactly once on an empty 84 Replay and preserve its ordinary manage pipeline."""
    require(isinstance(run, replay.Replay) and run.arm == candidate
            and candidate != replay.chain.STRICT and candidate in run.probes
            and not hasattr(run, 'dif_overrides') and not run.book.tape
            and not run.book.fills and not run.book.positions and not run.book.pending_opens
            and not run.book.pending_exits and not run.attempts and not run.managed and not run.reviews
            and set(run.managers) == set(run.segments) and all(type(m) is original.ManagementReplay
            and m.require_p9_handover and not m.allow_reviewed_b16 for m in run.managers.values()), 'EMPTY_84_REPLAY')
    run.managers = {key: ManagementReplay(m.product, m.contract, m.sessions) for key, m in run.managers.items()}
    run.dif_overrides = []
    run.policy = f'{run.policy}:{POLICY}'
    book = run.book
    run.book = type(book)(replay.digest((book.run_id, run.policy)), book.policy, calendar=book.calendar)
    original_manage = run.manage

    def manage(minute):
        bar = minute.execution.bar
        key, at = bar.physical_contract, bar.bar_end
        owner, position = run.managers[key], run.book.positions[key]
        tape, market = run.segments[key]
        gross = replay.chain.base.current_gross(position, bar.close, minute.execution.facts.multiplier)
        review = review_upper(market, owner, owner.state.period.active_frequency, at, position.side,
                             gross_floating=gross)
        if review is None:
            return original_manage(minute)
        owner.dif_review = review
        run.segments[key] = tape, UpperView(market, review)
        try:
            result = original_manage(minute)
            if receipt := owner.dif_receipt:
                stamp = owner.state.period.active_since
                command = run.book.handover_commands[position.position_id, stamp]
                require(command.approval.evidence_id == receipt['candidate_approval'] and command.target == review.target
                        and run.book.management_period(key) == owner.state.period, 'P9_RECEIPT')
                run.dif_overrides.append(receipt | dict(p9_receipt=asdict(command)))
            return result
        finally:
            run.segments[key] = tape, market
            owner.dif_review = owner.dif_receipt = None

    run.manage = manage
    return run
