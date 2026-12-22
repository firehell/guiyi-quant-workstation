"""Dynamic protection and a single optional second tranche, driven only by native receipts."""
from bisect import bisect_left
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal as D

from app.backtest_center.codec import digest
from app.backtest_center.signed_futures import SignedRollover
from guiyi_quant import subing_original_risk23 as p7, subing_original_risk27 as p9
from guiyi_quant.subing_one_lot import planned_loss
from guiyi_quant.subing_original.account import Fill, Lot, OpenRequest, ResearchPolicy
from guiyi_quant.subing_original.exits import change_basis
from guiyi_quant.subing_original.holding import HandoverApproval, HoldingObservation
from scripts.research import subing_course_holding as base, subing_course_replay as original
from scripts.research.subing_course_market import check
from scripts.research.subing_course_receipts import CourseRun, DatedLeg, ReceiptState
from scripts.research.subing_dynamic_signals import enabled

AT = datetime.fromisoformat
VERSION = 'dynamic_protection_day_v1'
BUDGET = D('0.005')


def tighten(side, entry, initial, previous, close, point):
    """Only the previously known stop may trigger on this close."""
    sign = 1 if side == 'LONG' else -1
    if previous is None and sign * (close - entry) < sign * (entry - initial):
        return None
    bound = entry if previous is None else previous
    swing = point['recent_low' if sign > 0 else 'recent_high']
    if swing is not None and sign * bound < sign * D(swing) < sign * close:
        bound = D(swing)
    return bound


def protect(side, close, stop, box, point):
    sign = 1 if side == 'LONG' else -1
    if stop is not None and sign * (close - stop) <= 0:
        return 'TRAILING_CLOSE'
    if box is not None and sign * (close - box) <= 0:
        return 'OPENING_PLATFORM_RETURN'
    if point['confirmed_divergence'] == ('TOP' if sign == 1 else 'BOTTOM'):
        return 'DIVERGENCE_CROSS'
    return None


def tranche(plan, minimum, equity):
    """Choose at most two equal tranches, each at least the dated exchange minimum."""
    if plan.status != 'P6_RISK_ESTIMATED':
        return plan
    check(plan.loss_per_lot > 0 and minimum >= 1, 'SIZING_INPUT')
    capacity = min(plan.target_lots, int(equity * BUDGET / plan.loss_per_lot))
    if capacity < minimum:
        return replace(plan, status='TRADE_BUDGET')
    qty = max(minimum, capacity // 2)
    return replace(plan, target_lots=qty, target_loss=plan.loss_per_lot * qty,
                   required_margin=plan.required_margin * qty / plan.target_lots)


class Book(ReceiptState):
    def estimate(self, basis):
        plan = super().estimate(basis)
        return tranche(plan, self.marks[basis.contract].minimum_order, self.day_start)

    def receipt(self, leg, row, attempt):
        key = leg.contract
        adding = bool(attempt.get('add_to'))
        prior = self.round_legs.get(key, [])
        if not adding and sum(f.action == 'OPEN' for f in prior) <= 1:
            return super().receipt(leg, row, attempt)
        # Unlike an atomic entry, a single exit can consume two native FIFO lots.
        # Use only the quantities and per-leg PnL already reconciled by SignedWitness.
        stamp = AT(row['native_fill_at']).astimezone(timezone.utc)
        day = leg.packet.minutes[stamp].session.day
        position = self.positions[key]
        request = (self.pending_opens if adding else self.pending_exits).pop(key)
        child = attempt['orders'][-1]
        qty = row['quantity']
        decision = request.decision_id if adding else request.intent_id
        target = request.quantity if adding else request.remaining
        check(attempt['decision'] == decision and child['native_order_id'] == row['native_order_id']
              and child['quantity'] == target and 0 < qty == child['filled'] <= target
              and position.side == row['direction'] and adding == (row['position_effect'] == 'OPEN'),
              'TRANCHE_IDENTITY')
        gross = D(0)
        if adding:
            check(len(prior) == 1 and prior[0].trading_day == day and prior[0].quantity >= qty
                  and position.position_id == attempt['add_to'], 'ADD_SCOPE')
        else:
            parts = [x for x in leg.witness.trades if x['native_exit_id'] == row['native_trade_id']]
            check(sum(x['quantity'] for x in parts) == qty and request.position_id == position.position_id
                  and (target == position.quantity) == (request.action == 'CLEAR'), 'EXIT_LEGS')
            gross = sum(D(x['net_pnl']) + D(x['fees']) for x in parts)
            if qty < target:
                self.pending_exits[key] = replace(request, remaining=target - qty)
        fill = Fill(row['native_trade_id'], decision, key, row['direction'], 'OPEN' if adding else request.action,
                    qty, D(row['price']), D(row['fee']), row['position_effect'].lower(), gross,
                    stamp, stamp, day, leg.packet.slice_hash, row['native_order_id'], leg.costs.rows_sha256)
        self.fills.append(fill)
        prior.append(fill)
        self.cash = leg.witness.realized_cash
        position.lots = [Lot(x.quantity, x.price, x.day) for x in leg.witness.lots]
        if not position.lots:
            del self.positions[key], self.round_legs[key]
            opened = sum(x.quantity for x in prior if x.action == 'OPEN')
            check(opened == sum(x.quantity for x in prior if x.action != 'OPEN'), 'ROUND_BALANCE')
            closed = p7.ClosedRound(position.position_id, key, 'EXECUTION_ONLY', opened,
                                    tuple(x.fill_id for x in prior), stamp, day,
                                    sum(x.gross for x in prior), sum(x.fee for x in prior))
            counts, halted, rounds, ids, _ = p7.rules._rounds(self.risk, self._frame(stamp, (closed,)))
            self.risk = replace(self.risk, counters=tuple(sorted(counts.items())),
                                halted_products=tuple(sorted(halted.items())), round_ids=rounds, fill_ids=ids)
            self.closed_rounds.append(closed)
        return fill


class Manager(base._Manager):
    def __init__(self, physical, book, log, variant, points):
        super().__init__(physical, book, log)
        self.variant, self.points = variant, points
        self.queued_add = self.trail = self.box = None
        self.add_sent = False

    def receive(self, fill):
        s = self.state
        if fill.action == 'OPEN' and s.quantity:
            check(fill.contract == s.contract and fill.decision_id == self.queued_add and s.as_of < fill.fill_at
                  and fill.side == s.exit_state.side and fill.fill_id not in s.fill_ids and not self.pending
                  and s.quantity + fill.quantity == self.book.positions[s.contract].quantity, 'ADD_RECEIPT')
            self.state = replace(s, as_of=fill.fill_at, quantity=s.quantity + fill.quantity,
                                 fill_ids=s.fill_ids | {fill.fill_id})
            self.queued_add = None
            return
        super().receive(fill)
        if fill.action == 'OPEN':
            self.add_sent, self.trail = False, None

    def _time_exit(self, bar, gross):
        timed = super()._time_exit(bar, gross)
        if not enabled(self.variant, 'protect'):
            return timed
        point = self.points[bar.frequency][bar.end]
        check(point['source'] == bar.source and point['ready']
              and AT(point['confirmed_at']) == bar.known_at, 'MANAGEMENT_SOURCE')
        position = self.book.positions[bar.contract]
        entry = self.book.round_legs[bar.contract][0].price
        reason = protect(position.side, bar.close, self.trail, self.box, point)
        self.trail = tighten(position.side, entry, position.protective_stop, self.trail, bar.close, point)
        if bar.frequency == '1d':
            self.completed += 1
            if self.completed >= 3 and gross <= 0:
                timed = 'DAILY_NO_PROFIT'
        return reason or timed

    def _record(self, at, freq, handover=None, **detail):
        super()._record(at, freq, handover, trail_next=str(self.trail) if self.trail is not None else None,
                        elapsed=self.completed, **detail)

    def _promote(self, bar, gross):
        if bar.frequency != '60m' or not enabled(self.variant, 'daily'):
            return super()._promote(bar, gross)
        if self.safe < 6 or self.pending or gross <= 0:
            return None
        ends = self.physical.ends['1d']
        idx = bisect_left(ends, bar.end) - 1
        pair = self.physical.pair('1d', ends[idx]) if idx >= 1 else None
        held = self.state.exit_state
        if not pair:
            return None
        a, b = pair
        sign = 1 if held.side == 'LONG' else -1
        if not (held.basis_since < b.end and b.known_at < bar.end and
                all(sign * x > 0 for x in (b.close - b.ema, b.ema - a.ema, b.dif - b.dea))):
            return None
        observation = HoldingObservation(bar.product, bar.contract, '1d', b.end, b.known_at, True)
        approval = HandoverApproval(f'{VERSION}:{bar.source}', held.position_id, bar.product, bar.contract,
                                    '60m', '1d', b.end, bar.known_at)
        self.book.apply(p9.ManagementHandover(approval, observation))
        period = self.book.management_period(bar.contract)
        check(period.handover_evidence_id == approval.evidence_id, 'DAILY_TRANSFER')
        self.state = replace(self.state, period=period, exit_state=change_basis(held, '1d', period.active_since))
        self.safe = self.completed = 0
        return dict(active_frequency='1d', active_since=period.active_since.isoformat(),
                    evidence=approval.evidence_id, upper_end=b.end.isoformat())


class Policy(original.Policy):
    def __init__(self, uid, specs, physical, selected, ticks, variant, points):
        self.variant, self.points = variant, points
        self.staged = variant in ('stage', 'daily', 'focus')
        risk = ResearchPolicy((specs[0][0].product,), slippage_ticks=ticks)
        self.book = (Book if self.staged else ReceiptState)(uid, risk, calendar=original.calendar(specs))
        self.rows, self.physical, self.managed, self.attempts = selected, physical, [], []
        self.managers = {key: Manager(part, self.book, self.managed, variant, points[key])
                         for key, part in physical.items()}

    def request(self, minute, signal):
        status = super().request(minute, signal)
        if status == 'QUEUED':
            point, side = signal['structure'], signal['side']
            edge = point['box_high' if side == 'LONG' else 'box_low']
            self.managers[signal['contract']].box = D(edge) if edge and point['break_side'] == side else None
        return status


def add_request(policy, key, at):
    """One profitable continuation beyond the prior extreme, never add to a losing position."""
    b, manager = policy.book, policy.managers[key]
    held = manager.state
    if (manager.add_sent or not held.quantity or manager.pending or held.period.handover_evidence_id
            or held.exit_state.last_bar_end != at or len(b.round_legs[key]) != 1 or b._gate(held.product)):
        return None
    minute = b.marks[key]
    first, = b.round_legs[key]
    basis, plan = b.plans[first.decision_id]
    bar = minute.execution.bar
    if (first.trading_day != bar.trading_day or first.fill_at >= at or bar.bar_end != at
            or first.quantity != plan.target_lots or first.quantity < minute.minimum_order):
        return None
    prev, cur = manager.physical.pair(basis.frequency, at)
    sign = 1 if first.side == 'LONG' else -1
    prior = prev.high if sign == 1 else prev.low
    if not all(sign * v > 0 for v in (cur.close - first.price, cur.close - prior, cur.dif - cur.dea)):
        return None
    facts = minute.execution.facts
    tick = b.policy.slippage_ticks
    px = cur.close + sign * tick * facts.tick_size
    losses = [planned_loss(price, plan.execution_protection, first.side, facts, tick)
              for price in (first.price, px)]
    if any(x is None for x in losses) or sum(losses) * first.quantity > b.day_start * BUDGET:
        return None
    evidence = digest([VERSION, 'ADD', first.decision_id, cur.source, prev.source])
    return OpenRequest(b.run_id + ':' + evidence, held.product, key, first.side, first.quantity,
                       cur.known_at, plan.formula_price, evidence, True)


class Leg(DatedLeg):
    def cancel_entry(self, at, reason):
        if not self.pending.get('add_to'):
            return super().cancel_entry(at, reason)
        policy = self.manager.policy
        req = policy.book.pending_opens.pop(self.contract)
        manager = policy.managers[self.contract]
        check(manager.queued_add == req.decision_id == self.pending['decision'], 'ADD_CANCEL')
        manager.queued_add = None
        self.pending['reason'] = self.pending.get('reason') or reason
        self.pending = None

    def drive(self, minute, active, rolling):
        super().drive(minute, active, rolling)
        policy, key, at = self.manager.policy, self.contract, minute.end
        if (not active or rolling or not policy.staged or self.pending or self.orders or self.manager.changed_at == at
                or not self.witness.quantity() or at + 2 * p9.MINUTE > minute.session.end):
            return
        request = add_request(policy, key, at)
        if not request:
            return
        book, manager = policy.book, policy.managers[key]
        pos = book.positions[key]
        check(not book.pending_exits and not book.pending_opens and request.decision_id not in book.plans,
              'ADD_PENDING')
        book.plans[request.decision_id] = book.plans[pos.position_id]
        book.pending_opens[key] = request
        manager.queued_add, manager.add_sent = request.decision_id, True
        self.queue(at, minute.close, 'OPEN', request, at.isoformat())
        self.pending['add_to'] = pos.position_id

    def guard(self, at):
        # A queued top-up was submitted before the minute close. The close
        # can invalidate it via P7, which replaces it with a CLEAR obligation.
        if self.orders and self.manager.policy.staged:
            book = self.manager.policy.book
            key = self.contract
            for order, child, attempt in self.orders.values():
                if not attempt.get('add_to') or (key in book.pending_opens and key not in book.pending_exits):
                    continue
                owner = self.manager.policy.managers[key]
                check(len(self.orders) == 1 and key in book.pending_exits and self.pending
                      and self.pending['decision'] == book.pending_exits[key].intent_id
                      and owner.queued_add == attempt['decision'] and child['filled'] == 0, 'ADD_REVOKED')
                book.pending_opens.pop(key, None)
                owner.queued_add = None
                child['candidate_guard'] = 'ADD_REVOKED'
                if not order.is_final():
                    self.env.broker.cancel_order(order)
                return
        super().guard(at)
        if not self.manager.policy.staged:
            return
        from app.backtest_center.plus_reconcile import candidate_quote
        b = self.manager.policy.book
        for order, child, attempt in self.orders.values():
            if child['position_effect'] != 'OPEN' or child.get('candidate_guard') or order.is_final():
                continue
            key = self.contract
            request = b.pending_opens[key]
            minute = self.packet.minutes[at]
            day = minute.session.day
            ticks = self.config.slippage_ticks
            price, blocked = candidate_quote(minute, self.packet.days[day], self.tick, ticks,
                                              buying=child['side'] == 'BUY')
            check(not blocked, 'GUARD_PRICE')
            _, plan = b.plans[request.decision_id]
            facts = self.manager.minutes[key, at].execution.facts
            loss = planned_loss(price, plan.execution_protection, request.side, facts, ticks)
            reason = None
            if loss is None:
                reason = 'PROTECTION_GAP'
            elif attempt.get('add_to'):
                first, = b.round_legs[key]
                sign = 1 if request.side == 'LONG' else -1
                initial = planned_loss(first.price, plan.execution_protection, first.side, facts, ticks)
                if day != first.trading_day or sign * (minute.open - first.price) <= 0 or initial is None:
                    reason = 'ADD_NOT_PROFITABLE'
                else:
                    loss += initial
                    rate = self.rates[day]['margin' if sign == 1 else 'short_margin']
                    margin = 2 * request.quantity * self.multiplier * max(price, minute.open) * rate
                    if margin > (b.cash - loss * request.quantity) * b.policy.margin_fraction:
                        reason = 'ADD_MARGIN'
            if not reason and loss * request.quantity > b.day_start * BUDGET:
                reason = 'TRADE_BUDGET'
            if reason:
                child['candidate_guard'] = reason
                self.env.broker.cancel_order(order)


class DynamicRun(CourseRun):
    leg_type = Leg

    def result(self, native):
        # The engine counts opening legs. The independent audit additionally groups
        # complete flat-to-flat rounds without mutating native IDs or native metrics.
        result = SignedRollover.result(self, native)
        check(len(self.applications) == len(self.schedule)
              and len(self.policy.book.fills) == len(self.fills), 'NATIVE_APPLICATIONS')
        result['report'].update(applications=self.applications, filters=self.filters,
                                management=self.policy.managed,
                                terminal_positions=[r for r in result['trades'] if r['status'] == 'OPEN'])
        return result
