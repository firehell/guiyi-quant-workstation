"""JM15 research adapter. Decisions consume only Backtest Center native receipts."""
from dataclasses import replace
from datetime import datetime, timezone
from decimal import Decimal as D

from guiyi_quant import subing_original_risk23 as p7, subing_original_risk27 as p9
from guiyi_quant.subing_original.account import Fill, Lot, OpenRequest, OrderEvent, Position, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.entry import EntryIntent

from .codec import digest
from .execution_ticks import execution_tick
from .native_plus import AVAILABILITY
from .native_signal_bars import intraday_endpoints
from .plus_inputs import MINUTE, local
from .plus_reconcile import candidate_quote, raw_money, text
from .rollover_trial import _require
from .signed_account import fee_per_lot
from .signed_futures import SignedLeg, SignedRollover


class DecisionState(p9.Account):
    """P6 sizing, P7 discipline and P9 protection only. No legacy executions."""
    def _minute_batch(self, *args):
        raise RuntimeError("NATIVE_RECEIPTS_REQUIRED")

    _try_open = _try_close = _fill_open = _append_fill = _minute_batch

    def observe(self, minute, cash, previous_equity):
        bar = minute.execution.bar
        key, at, day = bar.physical_contract, bar.bar_end, bar.trading_day
        if day != self.day:
            _require(self._previous_close_proven(), "JM_PREVIOUS_CLOSE")
            self.day_start, self.day, self.day_halted = previous_equity, day, False
        self.cash = cash
        self.marks[key] = minute
        if minute.active_rank1:
            self.rank1[bar.product] = key
        self.last_at = self.last_received_at = self.last_command_at = at
        self.bases.clear()
        self._can_bind_day_start = True
        self._missing_current = set()
        self._check_day_loss(at)
        self.risk = replace(self.risk, last=self._frame(at))

    def receipt(self, leg, row, attempt):
        key = leg.contract
        at = datetime.fromisoformat(row['native_fill_at']).astimezone(timezone.utc)
        day = leg.packet.minutes[at].session.day
        opening = row['position_effect'] == 'OPEN'
        request = (self.pending_opens if opening else self.pending_exits).pop(key)
        decision = request.decision_id if opening else request.intent_id
        _require(attempt['decision'] == decision and row['quantity'] == request.quantity, "JM_NATIVE_PARTIAL")
        gross = D(0)
        if not opening:
            trade = leg.witness.trades[-1]
            _require(trade['native_exit_id'] == row['native_trade_id'], 'JM_TRADE')
            gross = D(trade['net_pnl']) + D(trade['fees'])
        fill = Fill(row['native_trade_id'], decision, key, row['direction'], 'OPEN' if opening else request.action,
                    row['quantity'], D(row['price']), D(row['fee']), row['position_effect'].lower(), gross,
                    at, at, day, leg.packet.slice_hash, row['native_order_id'], leg.costs.rows_sha256)
        self.fills.append(fill)
        self.cash = leg.witness.realized_cash
        lots = [Lot(l.quantity, l.price, l.day) for l in leg.witness.lots]
        if opening:
            self.positions[key] = Position(decision, leg.config.product, key, fill.side, lots, request.risk_stop)
            self.round_legs[key] = [fill]
        else:
            self.round_legs[key].append(fill)
            if lots:
                self.positions[key].lots = lots
            else:
                del self.positions[key]
                legs = self.round_legs.pop(key)
                first = legs[0]
                closed = p7.ClosedRound(first.decision_id, key, 'EXECUTION_ONLY', first.quantity,
                                        tuple(f.fill_id for f in legs), at, day,
                                        sum(f.gross for f in legs), sum(f.fee for f in legs))
                counts, halted, rounds, ids, _ = p7.rules._rounds(self.risk, self._frame(at, (closed,)))
                self.risk = replace(self.risk, counters=tuple(sorted(counts.items())),
                                    halted_products=tuple(sorted(halted.items())), round_ids=rounds, fill_ids=ids)
                self.closed_rounds.append(closed)
        return fill


def queue_entry(policy, minute, signal):
    """Size at the current completed close, including any V7 recovery."""
    b = policy.book
    bar = minute.execution.bar
    key, at, day = bar.physical_contract, bar.bar_end, bar.trading_day
    side, stamp = signal['side'], at + p9.TICK
    _, current = policy.segments[key][0].pair('15m', at)
    _require(D(current['close']) == bar.close and current['completed'], 'JM_RECOVERY_BAR')
    source = digest([signal, current['source']])
    basis = p9.Basis(key, side, '15m', at, D(current['ema']), source)
    plan = b.estimate(basis)
    if plan.status != 'P6_RISK_ESTIMATED':
        return plan.status
    halted = dict(b.risk.halted_products).get(bar.product)
    session = b._active_session(bar)
    if halted and halted < day and stamp <= session.end and b._gate(bar.product) == p7.STREAK:
        clock = p7.rules.Completion(key, '15m', at, stamp, session)
        b.apply(p7.ReviewOpportunity(p7.rules.Opportunity(key, day, at, stamp, source, True, clock)))
    if gate := b._gate(bar.product):
        return gate
    request = OpenRequest(f'{b.run_id}:{source}', bar.product, key, side, plan.target_lots,
                          stamp, plan.formula_price, source, True)
    b.apply(basis)
    b.apply(SubmitOpenings(stamp, (request,)))
    if key not in b.pending_opens:
        return b.order_events[-1].reason
    policy.managers[key].queue(EntryIntent(request.decision_id, bar.product, key, side, stamp, '15m', at, day))
    return 'QUEUED'


class SubingLeg(SignedLeg):
    def __init__(self, owner, index, config, packet, costs, through):
        self.manager, self.index = owner, index
        self.config, self.contract, self.packet, self.costs = config, config.contract, packet, costs
        self.execution_days = tuple(packet.days)
        self.engine_start = self.execution_days[0]
        self.initial_session = next(s.start for s in packet.sessions if s.day >= config.start)
        self.through, self.tick = through, execution_tick(config.product, config.start)
        self.orders, self.pending, self.visited = {}, None, iter(packet.minutes)
        self.fills, self.markers, self.bars, self.attempts = [], [], [], []
        self.warmup = sum(at <= self.initial_session for at in intraday_endpoints(packet.sessions, '15m'))
        _require(self.warmup >= 120, 'JM_WARMUP')

    def submit_native(self, minute, attempt, qty, side, effect):
        """Submit a single market order and preserve the sleeve label in existing research receipts."""
        from rqalpha import api

        at, day, opening = minute.end, minute.session.day, effect == "OPEN"
        opened_today = sum(row["quantity"] for row in self.fills
                           if row["position_effect"] == "OPEN" and row["trading_day"] == day.isoformat())
        if not self.costs.order_quantity_admitted(day, qty, opening=opening, opened_today=opened_today):
            attempt["reason"] = "DATED_ORDER_QUANTITY_LIMIT"
            return
        buying = (side == "LONG") == opening
        reference = D(attempt["order_reference_price"])
        child = {"direction": side, "side": "BUY" if buying else "SELL", "quantity": qty, "filled": 0,
                 "sleeve": "anchor", "position_effect": effect, "candidate_open_at": at.isoformat(),
                 "candidate_bar_end": (at + MINUTE).isoformat(), "order_reference_price": text(reference)}
        attempt.update(trading_day=day.isoformat(), positions_before=self.manager.positions())
        attempt["orders"].append(child)
        with self.board.freeze(self.contract, reference):
            if opening:
                order = (api.buy_open if buying else api.sell_open)(self.contract, qty)
            else:
                order = (api.buy_close if buying else api.sell_close)(
                    self.contract, qty, close_today=effect == "CLOSE_TODAY")

        if not order:
            child["status"] = "NATIVE_ORDER_REJECTED"
            if opening:
                attempt["reason"] = child["status"]
            return
        _require(not isinstance(order, list) and local(order.datetime) == at and order.order_book_id == self.contract,
                 "PLUS_NATIVE_ORDER_IDENTITY_MISMATCH")
        child.update(native_order_at=at.isoformat(), native_order_id=str(order.order_id),
                     native_frozen_price=raw_money(reference, order.frozen_price))
        self.orders[order.order_id] = order, child, attempt
        if opening:
            # Shared portfolios dispatch after the sleeve has queued the request.
            attempt["submitted"] = True

    def guard(self, at):
        for order, child, _ in self.orders.values():
            _require(child['candidate_bar_end'] == at.isoformat(), 'JM_ORDER_CLOCK')
            m = self.packet.minutes[at]
            day = m.session.day
            price, blocked = candidate_quote(m, self.packet.days[day], self.tick,
                                              self.config.slippage_ticks, buying=child['side'] == 'BUY')
            if not blocked and child['position_effect'] == 'OPEN':
                b = self.manager.policy.book
                request = b.pending_opens[self.contract]
                sign = 1 if request.side == 'LONG' else -1
                daily = self.packet.days[day]
                fee = fee_per_lot(self.rates[day], 'OPEN', price, self.multiplier, self.config.commission_multiplier)
                cost = (fee + self.tick * self.config.slippage_ticks * self.multiplier) * request.quantity
                rate = self.rates[day]['margin' if sign > 0 else 'short_margin']
                margin = request.quantity * self.multiplier * max(price, m.open) * rate
                _, plan = b.plans[request.decision_id]
                if sign * (price - request.risk_stop) <= 0:
                    blocked = 'P6_STOP_CROSSED'
                elif margin > (b.cash - cost) * b.policy.margin_fraction:
                    blocked = 'P7_MARGIN'
                elif not all(daily.limit_down <= value <= daily.limit_up for value in
                             (request.risk_stop, plan.execution_protection, plan.exit_with_slippage)):
                    blocked = 'P6_STOP_OUTSIDE_LIMITS'
            if blocked:
                child['candidate_guard'] = blocked
                if not order.is_final():
                    self.env.broker.cancel_order(order)

    def record_fill(self, event):
        _, child, attempt = self.orders[event.trade.order_id]
        row = self.record_native_fill(event)
        row.update(role=attempt['role'], signal_available_at=attempt['signal_available_at'],
                   signal_bar_end=attempt['signal_bar_end'], positions_before=attempt['positions_before'],
                   positions_after=self.manager.positions(), origin=attempt['origin'])
        policy = self.manager.policy
        policy.managers[self.contract].receive(policy.book.receipt(self, row, attempt))
        self.manager.changed_at = datetime.fromisoformat(row['native_fill_at'])
        self.pending = None
        return row

    def cancel_entry(self, at, reason):
        # A dated admission or portfolio rejection precedes cleanup/rollover.
        orders = self.pending.get('orders', ())
        if self.pending.get('reason'):
            reason = self.pending['reason']
        elif orders and orders[-1].get('status') == 'REJECTED':
            reason = 'NATIVE_ORDER_REJECTED'
        policy = self.manager.policy
        request = policy.book.pending_opens.pop(self.contract)
        policy.managers[self.contract].cancel(OrderEvent(request.decision_id, self.contract, at, 'CANCELLED', reason))
        self.pending['reason'] = reason
        self.pending = None

    def drive(self, minute, active, rolling):
        at, key = minute.end, self.contract
        policy, b = self.manager.policy, self.manager.policy.book
        opening = key in b.pending_opens
        if not active:
            if opening:
                self.cancel_entry(at, 'ROLLOVER')
            return
        if self.pending and opening and (self.pending.get('submitted') or self.pending.get('reason')):
            self.cancel_entry(at, 'NATIVE_UNFILLED')
            self.manager.changed_at = at
        elif rolling and opening:
            self.cancel_entry(at, 'ROLLOVER')
        if rolling and b.day != minute.session.day:
            _require(b._previous_close_proven(), 'ROLL_PREVIOUS_CLOSE')
            b.day_start = D(self.manager.equity[-1]['equity'])
            b.day, b.day_halted = minute.session.day, False
            b.day_start_known_at = at.astimezone(timezone.utc)
        if rolling and self.witness.quantity():
            b._protect(b.positions[key], at.astimezone(timezone.utc), 'RANK1_CHANGED_CLOSE_OLD')
            policy.sync_exit(key)
            self.queue(at, minute.close, 'ROLL_CLOSE_OLD', b.pending_exits[key])
        if self.pending and at > datetime.fromisoformat(self.pending['signal_available_at']) and at + MINUTE <= minute.session.end:
            if key in b.pending_opens:
                req = b.pending_opens[key]
                self.submit_native(minute, self.pending, req.quantity, req.side, 'OPEN')
            else:
                effect = 'CLOSE_TODAY' if self.witness.lots[0].day == minute.session.day else 'CLOSE'
                self.submit_native(minute, self.pending, b.pending_exits[key].remaining, b.positions[key].side, effect)
        if rolling:
            return
        signal = self.manager.schedule.get(at)
        if not (signal or b.positions or b.day != minute.session.day or at == minute.session.end
                or self.manager.changed_at == at):
            return
        mark = self.manager.minutes[key, at]
        previous = D(self.manager.equity[-1]['equity']) if self.manager.equity else self.config.initial_capital
        b.observe(mark, self.witness.realized_cash, previous)
        manager = policy.managers[key]
        policy.sync_exit(key)
        if b.expects_management_close(key):
            policy.manage(mark)
        if obligation := manager.minute_mark(mark):
            b.apply(SubmitExit(obligation))
        if key in b.pending_exits:
            req = b.pending_exits[key]
            self.queue(at, minute.close, req.action, req)
        if signal:
            changed = self.manager.changed_at == at
            if signal['wait']:
                status = ('SAME_CLOCK_CHANGE_OR_OCCUPIED' if changed or b.positions or b.pending_opens or b.pending_exits
                          else queue_entry(policy, mark, signal))
            else:
                policy.attempt(mark, policy.rows[at], changed)
                status = policy.attempts[-1]['status']
            self.manager.applications.append(dict(signal, status=status))
            if status == 'QUEUED':
                self.queue(at, minute.close, 'OPEN', b.pending_opens[key], signal['origin'])
        _require(self.witness.quantity() == manager.state.quantity and manager.pending == b.pending_exits.get(key),
                 'JM_POLICY_POSITION_DRIFT')

    def queue(self, at, price, role, req, origin=None):
        decision = req.decision_id if role == 'OPEN' else req.intent_id
        if self.pending and self.pending['decision'] == decision and self.pending['role'] == role:
            return
        available = at + AVAILABILITY
        self.pending = dict(signal_id=digest([self.manager.identity, decision, role]), decision=decision,
                            contract=self.contract, role=role, action=role, origin=origin,
                            signal_bar_end=at.isoformat(), signal_available_at=available.isoformat(),
                            effective_after=available.isoformat(), order_reference_price=text(price), orders=[],
                            reasons=list(getattr(req, 'reasons', ())))
        self.attempts.append(self.pending)


class SubingRun(SignedRollover):
    leg_type = SubingLeg
    changed_at = None

    def handoff(self, at, close=None):
        # The native handoff clears the old leg's queue. Cancel the matching
        # unsubmitted decision first so it cannot survive into the new leg.
        old = self.legs[self.active]
        request = self.policy.book.pending_opens.get(old.contract)
        if request is not None:
            _require(old.pending and old.pending['decision'] == request.decision_id
                     and old.pending['role'] == 'OPEN' and not old.orders, 'ROLL_PENDING_IDENTITY')
            old.cancel_entry(at, 'ROLLOVER')
        super().handoff(at, close)

    def result(self, native):
        result = super().result(native)
        _require(len(self.applications) == len(self.schedule) and
                 len(self.policy.book.fills) == len(self.fills) and
                 len(self.policy.book.closed_rounds) == result['summary']['metrics']['trade_count']['value'],
                 'JM_APPLICATIONS_OR_ROUNDS')
        result['report'].update(applications=self.applications, filters=self.filters)
        return result
