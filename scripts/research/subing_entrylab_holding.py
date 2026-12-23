"""Offline entry study. A completed close may improve only the following close's protection.

Camp 3 lesson 008 suggests a moving profit floor. One prior mean TR and the
exact retained fraction are research choices, not a guaranteed fill price.
"""
from dataclasses import replace
from decimal import Decimal as D, localcontext

from app.backtest_center.codec import digest
from app.backtest_center.plus_reconcile import MONEY_CONTEXT
from scripts.research import subing_evolve_settle as settle
from scripts.research import subing_relearn_holding as holding
from scripts.research.subing_course_market import check

AT = settle.AT
VERSION = 'subing_entrylab_profit_lock_v1'
FRACTION = D('0.60')


class Trail(holding.Manager):
    """Preserve all hard exits, prior structural levels and the usual handover."""

    def _protection(self, bar, gross, cross):
        previous = self.trail
        hard, soft = super()._protection(bar, gross, cross)
        target = self._context.target
        if (hard or self.pending or gross <= 0 or target is None
                or self.state.period.handover_evidence_id is not None):
            return hard, soft
        pos = self.book.positions[bar.contract]
        sign = 1 if pos.side == 'LONG' else -1
        with localcontext(MONEY_CONTEXT):
            if holding.favorable(pos.lots, sign, bar.close, target):
                mean = sum(lot.price * lot.quantity for lot in pos.lots) / pos.quantity
                candidate = mean + FRACTION * (bar.close - mean)
                if self.trail is None or sign * (candidate - self.trail) > 0:
                    self._raised = dict(through=bar.end.isoformat(), source=bar.source,
                                        target=str(target), fill_mean=str(mean), close=str(bar.close),
                                        previous=None if previous is None else str(previous),
                                        level=str(candidate))
                    self.trail = candidate
        return hard, soft

    def _record(self, at, freq, handover=None, **detail):
        if getattr(self, '_raised', None):
            check(AT(self._raised['through']) == at, 'LOCK_CLOCK')
            detail['locked_profit'], self._raised = self._raised, None
        super()._record(at, freq, handover, **detail)


def build(inputs, points, snap, events, chosen):
    """Use the settled native REDUCE/CLEAR ordering for every arm. Never vary the add rule."""
    specs, segments, rank, minutes, physical = inputs
    uid, ticks = digest(snap), snap['ticks']
    legs = [(replace(c, initial_capital=D('1000000'), slippage_ticks=ticks,
                     strategy_id=snap['decision_policy']), p, cost) for c, p, cost in specs]
    cfg = replace(legs[0][0], end=legs[-1][0].end)
    run = settle.Run(cfg, uid, legs, {c.contract: t for c, _, t in legs}, segments, rank, snap, lambda _: None)
    policy = settle.dev.management.Policy(uid, legs, physical, chosen, ticks, points, 'rules')
    if snap['arm'] == 'trail':
        policy.managers = {k: Trail(p, policy.book, policy.managed, 'daily', points[k])
                           for k, p in physical.items()}
    run.policy = policy
    run.schedule, run.filters, run.minutes, run.applications = chosen, events, minutes, []
    return run


def verify(body, bars, arm):
    """Read the filled FIFO balance and independently reconcile each raised level."""
    from scripts.research.subing_direction_audit import _bar

    selected = {(a['contract'], AT(a['at'])): a for a in body['applications'] if a['status'] == 'QUEUED'}
    tape = [(AT(f['native_fill_at']), 0, f) for f in body['native_fills']]
    tape.extend((AT(m['at']), 1, m) for m in body['management'])
    lots, raised = [], 0
    for at, managed, row in sorted(tape, key=lambda v: v[:2]):
        key, qty = row['contract'], row['quantity']
        if not managed:
            check(qty > 0, 'LOCK_QUANTITY')
            if row['position_effect'] == 'OPEN':
                if not lots:
                    entry = selected[key, AT(row['signal_bar_end'])]
                    transferred, previous = False, None
                lots.append((row, qty))
            else:
                while qty:
                    check(lots and lots[0][0]['contract'] == key, 'LOCK_BALANCE')
                    fill, left = lots.pop(0)
                    if left > qty:
                        lots.insert(0, (fill, left - qty))
                    qty -= min(left, qty)
            continue
        check(lots and sum(q for _, q in lots) == qty
              and all(f['contract'] == key and f['direction'] == row['side'] for f, _ in lots), 'LOCK_POSITION')
        level = row.get('trail_next')
        sign = 1 if row['side'] == 'LONG' else -1
        check(previous is None or level is not None and sign * (D(level) - D(previous)) >= 0, 'LOCK_LOOSENED')
        if 'locked_profit' in row:
            proof = row['locked_profit']
            check(arm == 'trail' and not transferred and row['frequency'] == entry['frequency']
                  and entry['target'] is not None and D(proof['target']) == D(entry['target']) > 0
                  and AT(proof['through']) == at and proof['previous'] == previous and level is not None
                  and D(row['gross']) > 0 and 'TRAILING_CLOSE' not in row['reasons'], 'LOCK_CONTEXT')
            _, bar = _bar(bars, key, row['frequency'], at)
            with localcontext(MONEY_CONTEXT):
                close = D(bar['close'])
                cost = sum(D(f['price']) * q for f, q in lots)
                mean = cost / qty
                check(proof['source'] == bar['source'] and D(proof['close']) == close
                      and D(proof['fill_mean']) == mean
                      and sign * (qty * close - cost) >= qty * D(entry['target'])
                      and D(proof['level']) == D(level) == mean + FRACTION * (close - mean)
                      and (previous is None or sign * (D(level) - D(previous)) > 0), 'LOCK_PRICE')
            raised += 1
        transferred, previous = transferred or bool(row['handover']), level
    return raised
