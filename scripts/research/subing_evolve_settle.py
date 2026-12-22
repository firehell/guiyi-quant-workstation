"""Version the add arm's outstanding reduce/clear receipt ordering. Keep every original fill."""
from dataclasses import replace
from decimal import Decimal as D
import os
import sys

if __name__ == '__main__' and '--native' in sys.argv:
    sys.path.append(os.environ['V5_API_LIB'])

from app.backtest_center.codec import digest
from scripts.research import subing_evolve_develop as dev
from scripts.research.subing_course_market import check
from scripts.research.subing_evolve_engine import AT, study

ROOT, WINDOWS, ARMS = dev.ROOT, dev.WINDOWS, dev.ARMS
derive = dev.derive
VERSION = 'native_submitted_reduce_then_residual_clear_v2'


def reconcile(old, clear, position, order, attempt, queued, key):
    """The clear was not available when this child was submitted. It can only own the balance."""
    sent = AT(order['native_order_at'])
    check(old.contract == clear.contract == position.contract == key
          and old.position_id == clear.position_id == position.position_id
          and old.action == attempt['role'] == 'REDUCE' and old.intent_id == attempt['decision']
          and clear.action == queued['role'] == 'CLEAR' and clear.intent_id == queued['decision']
          and old.intent_id != clear.intent_id and not queued['orders']
          and old.confirmed_at < sent == AT(order['candidate_open_at']) == AT(queued['signal_bar_end'])
          and sent <= clear.confirmed_at <= AT(queued['signal_available_at']) < AT(order['candidate_bar_end'])
          and AT(attempt['signal_available_at']) < sent
          and 0 < old.remaining == order['quantity'] < clear.remaining == clear.quantity == position.quantity
          and order['position_effect'] in ('CLOSE', 'CLOSE_TODAY')
          and order['direction'] == position.side and not order['filled'], 'REDUCE_CLEAR_CLOCK')


class Leg(dev.management.Leg):
    def submit_native(self, minute, attempt, qty, side, effect):
        if attempt['role'] == 'REDUCE':
            request = self.manager.policy.book.pending_exits[self.contract]
            check(request.intent_id == attempt['decision'] and request.remaining == qty, 'REDUCE_SUBMISSION')
            self.reduction = request
        return super().submit_native(minute, attempt, qty, side, effect)

    def record_fill(self, event):
        _, child, attempt = self.orders[event.trade.order_id]
        if attempt['role'] != 'REDUCE' or attempt is self.pending:
            return super().record_fill(event)
        key, policy = self.contract, self.manager.policy
        b, manager = policy.book, policy.managers[key]
        old, clear, queued = self.reduction, b.pending_exits[key], self.pending
        check(queued and len(self.orders) == 1 and clear == manager.pending, 'REDUCE_OWNER')
        reconcile(old, clear, b.positions[key], child, attempt, queued, key)
        # Accept the actual submitted order under its own identity, including FIFO, fees and partial fills.
        b.pending_exits[key] = old
        manager.state = replace(manager.state, exit_state=replace(manager.state.exit_state, pending=old))
        receipt = super().record_fill(event)
        left = clear.quantity - receipt['quantity']
        check(0 < receipt['quantity'] <= old.remaining and receipt['native_order_id'] == child['native_order_id']
              and left == b.positions[key].quantity == manager.state.quantity == self.witness.quantity()
              and manager.pending == b.pending_exits.get(key), 'REDUCE_BALANCE')
        # Any residual REDUCE has been superseded. Keep the clear's original time, reason and identity.
        residual = replace(clear, remaining=left)
        b.pending_exits[key] = residual
        manager.state = replace(manager.state, exit_state=replace(manager.state.exit_state, pending=residual))
        self.pending = queued
        queued['prior_reduction'] = dict(signal=attempt['signal_id'], order=child['native_order_id'],
                                         filled=receipt['quantity'], initial=clear.quantity, remaining=left)
        return receipt


class Run(dev.management.Run):
    leg_type = Leg


def identity():
    fields = dev.identity()
    fields['pins'].update(dev.engine.pins([__file__]))
    return fields


def freeze(base, arm, rows, cuts, chosen):
    frozen = dev.freeze(base, arm, rows, cuts, chosen)
    if arm == 'add':
        frozen.pop('input_sha256')
        frozen.update(receipt_policy=VERSION, modules=dict(frozen['modules'], **identity()['pins']))
        frozen['input_sha256'] = digest(frozen)
    return frozen


def snapshot(frozen, events, chosen, arm, ticks):
    if arm == 'add':
        check(frozen['receipt_policy'] == VERSION and all(frozen['modules'][k] == v for k, v in
              identity()['pins'].items()), 'RECEIPT_POLICY')
    return dev.snapshot(frozen, events, chosen, arm, ticks)


def build(inputs, points, snap, events, chosen):
    if snap['arm'] != 'add':
        return dev.build(inputs, points, snap, events, chosen)
    specs, segments, rank, minutes, physical = inputs
    uid, ticks = digest(snap), snap['ticks']
    legs = [(replace(c, initial_capital=D('1000000'), slippage_ticks=ticks,
                     strategy_id=snap['decision_policy']), p, cost) for c, p, cost in specs]
    cfg = replace(legs[0][0], end=legs[-1][0].end)
    run = Run(cfg, uid, legs, {c.contract: t for c, _, t in legs}, segments, rank, snap, lambda _: None)
    run.policy = dev.management.Policy(uid, legs, physical, chosen, ticks, points, 'add')
    run.schedule, run.filters, run.minutes, run.applications = chosen, events, minutes, []
    return run


def dispatch(window, product, current, dry):
    check(not dry, 'CHECK_INPUTS_WITH_DEVELOP')
    def action(w, p, inputs, labels, loader):
        dev.engine.execute(sys.modules[__name__], w, p, inputs, loader, build)
    study.old.original.dispatch(window, product, current, action)


if __name__ == '__main__':
    dev.engine.launch(sys.modules[__name__])
