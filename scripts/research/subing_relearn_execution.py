"""Backtest Center policy. Native execution, P6/P7, cost and partial fills stay authoritative."""
from dataclasses import replace
from decimal import Decimal as D

from app.backtest_center.plus_reconcile import candidate_quote
from guiyi_quant import subing_original_risk29 as timing
from guiyi_quant.subing_original.account import ResearchPolicy
from scripts.research import subing_dynamic_management as baseline
from scripts.research import subing_relearn_add as add, subing_relearn_holding as holding
from scripts.research.subing_course_market import check
from scripts.research.subing_course_receipts import DatedLeg
from scripts.research.subing_direction import direction

AT = baseline.AT


def anchor(selected, minutes):
    """Only active, completed minutes of this contract and exchange date through the signal."""
    highs = {}
    found = set()
    for (key, at), mark in sorted(minutes.items()):
        if not mark.active_rank1:
            continue
        bar = mark.execution.bar
        day = bar.trading_day
        check(key == bar.physical_contract and bar.bar_end == bar.confirmed_at == mark.received_at == at
              and bar.source_identity and bar.high >= bar.close > 0, 'MINUTE_PREFIX')
        highs[key, day] = max(highs.get((key, day), bar.high), bar.high)
        if at in selected:
            row = selected[at]
            check(key == row['contract'] and at not in found and at == AT(row['at']), 'HIGH_ANCHOR')
            row.update(high=str(highs[key, day]), day=day.isoformat())
            found.add(at)
    check(found == selected.keys(), 'HIGH_COVERAGE')
    return selected


def one_lot(plan, minimum):
    if plan.status != 'P6_RISK_ESTIMATED':
        return plan
    if minimum > 1:
        return replace(plan, status='TRIAL_BELOW_MINIMUM')
    check(minimum == 1 and plan.target_lots > 0, 'TRIAL_TERMS')
    return replace(plan, target_lots=1, target_loss=plan.loss_per_lot,
                   required_margin=plan.required_margin / plan.target_lots)


class Book(baseline.Book):
    def estimate(self, basis):
        plan = super().estimate(basis)
        signal = self.signals[basis.bar_end]
        check((signal['contract'], signal['side'], signal['frequency'], D(signal['ema'])) ==
              (basis.contract, basis.side, basis.frequency, basis.ema), 'BASIS_IDENTITY')
        return one_lot(plan, self.marks[basis.contract].minimum_order) if signal['light'] else plan


class Tempo(holding.Manager):
    """Separate hypothesis for the initial intraday period, never an unconditional time stop."""
    def _protection(self, bar, gross, cross):
        hard, soft = super()._protection(bar, gross, cross)
        if (not hard and self.basis_bars == 7 and gross <= 0
                and self.state.period.handover_evidence_id is None):
            return 'NO_CONTINUATION_EIGHT', soft
        return hard, soft


class Policy(baseline.Policy):
    def __init__(self, uid, specs, physical, selected, ticks, points, arm):
        self.staged, self.variant, self.points = True, 'daily', points
        risk = ResearchPolicy((specs[0][0].product,), slippage_ticks=ticks)
        self.book = Book(uid, risk, calendar=baseline.original.calendar(specs))
        self.book.signals = selected
        self.rows, self.physical, self.managed, self.attempts, self.add_checks = selected, physical, [], [], []
        manager = Tempo if arm == 'tempo' else holding.Manager
        self.managers = {k: manager(p, self.book, self.managed, 'daily', points[k])
                         for k, p in physical.items()}

    def request(self, minute, signal):
        owner = self.managers[signal['contract']]
        owner.entry_context = signal
        try:
            return super().request(minute, signal)
        finally:
            owner.entry_context = None


def refusal(ctx, at, day, side, opening, quote, line):
    local = at.astimezone(timing.LOCAL)
    if day != ctx.day:
        return 'STALE_TRADING_DAY'
    if ctx.counter and local.date() == day and local.time() >= timing.TAIL_CLOCK:
        return 'COUNTER_TAIL'
    if direction(side, opening, line) != 'ALIGNED' or direction(side, quote, line) != 'ALIGNED':
        return 'EMA_CROSSED_BEFORE_EXECUTION'
    return None


class Leg(baseline.Leg):
    def queue(self, at, price, role, req, origin=None):
        super().queue(at, price, role, req, origin)
        if role == 'OPEN':
            policy = self.manager.policy
            basis, _ = policy.book.plans[req.decision_id]
            _, bar = policy.physical[self.contract].pair(basis.frequency, at)
            check(bar.end == at and at <= bar.known_at <= AT(self.pending['signal_available_at'])
                  and bar.close == price and bar.source, 'QUEUED_BAR')
            self.pending['confirmed_basis'] = dict(source=bar.source, ema=str(bar.ema),
                                                   known_at=bar.known_at.isoformat())

    def drive(self, minute, active, rolling):
        # Invoke the native driver once, replacing only the old add branch.
        DatedLeg.drive(self, minute, active, rolling)
        policy, key, at = self.manager.policy, self.contract, minute.end
        if (not active or rolling or self.pending or self.orders or self.manager.changed_at == at
                or not self.witness.quantity() or at + 2 * baseline.p9.MINUTE > minute.session.end):
            return
        request = baseline.add_request(policy, key, at)
        if not request:
            return
        book, manager = policy.book, policy.managers[key]
        pos, ctx = book.positions[key], manager._context
        check(ctx.position_id == pos.position_id, 'ADD_CONTEXT')
        first, = book.round_legs[key]
        freq = book.plans[pos.position_id][0].frequency
        if ctx.counter or ctx.light:
            review = dict(allow=False, reason='COUNTER' if ctx.counter else 'LIGHT',
                          at=at.isoformat(), contract=key)
        else:
            review = add.confirm(manager.physical, self.manager.minutes, key, freq, first, at, ctx.through)
        policy.add_checks.append(dict(review, parent=pos.position_id))
        if not review['allow']:
            return
        check(not book.pending_exits and not book.pending_opens and request.decision_id not in book.plans,
              'ADD_PENDING')
        book.plans[request.decision_id] = book.plans[pos.position_id]
        book.pending_opens[key] = request
        manager.queued_add, manager.add_sent = request.decision_id, True
        self.queue(at, minute.close, 'OPEN', request, at.isoformat())
        self.pending['add_to'] = pos.position_id

    def guard(self, at):
        super().guard(at)
        policy = self.manager.policy
        for order, child, attempt in self.orders.values():
            if child['position_effect'] != 'OPEN' or child.get('candidate_guard') or order.is_final():
                continue
            key, minute = self.contract, self.packet.minutes[at]
            day = minute.session.day
            quote, blocked = candidate_quote(minute, self.packet.days[day], self.tick,
                                              self.config.slippage_ticks, buying=child['side'] == 'BUY')
            basis, _ = policy.book.plans[attempt['decision']]
            manager = policy.managers[key]
            _, bar = manager.physical.pair(basis.frequency, AT(attempt['signal_bar_end']))
            pinned = attempt['confirmed_basis']
            check(not blocked and basis.contract == key and bar.source == pinned['source']
                  and bar.ema == D(pinned['ema']) and bar.known_at == AT(pinned['known_at'])
                  and bar.known_at <= AT(attempt['signal_available_at']) < AT(child['candidate_open_at']) < at,
                  'CANDIDATE_CLOCK')
            reason = refusal(manager._context, at, day, basis.side, minute.open, quote, bar.ema)
            if reason:
                child['candidate_guard'] = reason
                self.env.broker.cancel_order(order)


class Run(baseline.DynamicRun):
    leg_type = Leg

    def result(self, native):
        result = super().result(native)
        result['report']['add_checks'] = self.policy.add_checks
        return result
