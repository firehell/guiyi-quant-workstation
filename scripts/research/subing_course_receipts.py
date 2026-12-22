"""Consume native fills only. One native child expires after its candidate minute."""
from dataclasses import replace

from app.backtest_center.execution_ticks import execution_tick
from app.backtest_center.subing_jm_native import DecisionState, SubingLeg, SubingRun
from scripts.research.subing_course_market import check

RECEIPTS = 'native_actual_qty_cancel_open_retain_exit_v2'


class ReceiptState(DecisionState):
    """Keep the original target and child order intact, apply only the filled tranche.

    SignedLeg.verify_bar cancels the child's unfilled balance before another order.
    SubingLeg.drive sees only the remaining exit obligation on the next callback.
    """

    def receipt(self, leg, row, attempt):
        key = leg.contract
        opening = row['position_effect'] == 'OPEN'
        requests = self.pending_opens if opening else self.pending_exits
        parent = requests[key]
        expected = parent.quantity if opening else parent.remaining
        qty = row['quantity']
        child = attempt['orders'][-1]
        check((attempt['decision'], child['native_order_id'], child['quantity'], child['filled'])
              == (parent.decision_id if opening else parent.intent_id, row['native_order_id'], expected, qty)
              and row['contract'] == key and type(qty) is int and 0 < qty <= expected, 'RECEIPT')
        if not opening:
            pos = self.positions[key]
            check(pos.position_id == parent.position_id and pos.quantity >= expected
                  and (parent.action == 'CLEAR') == (pos.quantity == expected), 'EXIT_OWNERSHIP')
        if qty != parent.quantity:
            requests[key] = replace(parent, quantity=qty) if opening else replace(parent, quantity=qty, remaining=qty)
        fill = super().receipt(leg, row, attempt)
        if not opening and qty < expected:
            check(self.positions[key].quantity >= expected - qty, 'EXIT_REMAINDER')
            self.pending_exits[key] = replace(parent, remaining=expected - qty)
        return fill


class DatedLeg(SubingLeg):
    """Follow the same exchange day as Plus's bound TickSizeSlippage instrument."""
    def guard(self, at):
        if self.orders:
            self.tick = execution_tick(self.config.product, self.packet.minutes[at].session.day)
        return super().guard(at)


class CourseRun(SubingRun):
    leg_type = DatedLeg
