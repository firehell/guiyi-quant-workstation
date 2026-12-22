"""Three separate development experiments on the original Backtest Center receipt policy.

The one-range threshold, three safe closes, and four prior bars are hypotheses.
Never applied to the frozen hour study, live signals, or Paper.
"""
from bisect import bisect_left
from dataclasses import replace
from decimal import Decimal as D

from guiyi_quant.subing_original.exits import change_basis
from guiyi_quant.subing_original.holding import HandoverApproval
from scripts.research import subing_relearn_add as add
from scripts.research import subing_relearn_execution as execution
from scripts.research import subing_relearn_holding as holding
from scripts.research.subing_breadth_replay import favorable
from scripts.research.subing_course_market import check
from scripts.research.subing_course_receipts import DatedLeg
from scripts.research.subing_direction import direction

AT = execution.AT
VERSION = 'subing_evolve_management_v1'
ARMS = ('protect', 'early', 'add')
UPPER = {'15m': '30m', '30m': '60m', '60m': '1d'}


class Protect(holding.Manager):
    """Course 008/013. Raise the next close's floor only, without selling the winner now."""

    def _protection(self, bar, gross, cross):
        hard, soft = super()._protection(bar, gross, cross)
        target = self._context.target
        if (not hard and not self.pending and gross > 0 and target is not None
                and self.state.period.handover_evidence_id is None):
            pos = self.book.positions[bar.contract]
            sign = 1 if pos.side == 'LONG' else -1
            if favorable(pos.lots, sign, bar.close, target):
                price = sum(lot.price * lot.quantity for lot in pos.lots) / pos.quantity
                if self.trail is None or sign * (price - self.trail) > 0:
                    self.trail = price
                    self._raised = dict(through=bar.end.isoformat(), source=bar.source,
                                        target=str(target), fill_mean=str(price))
        return hard, soft

    def _record(self, at, freq, handover=None, **detail):
        if getattr(self, '_raised', None):
            check(AT(self._raised['through']) == at, 'PROTECT_CLOCK')
            detail['profit_floor'] = self._raised
            self._raised = None
        super()._record(at, freq, handover, **detail)


class Early(holding.Manager):
    """Course 005/013/016. P9 still independently checks the upper clock, position and profit."""

    def _promote(self, bar, gross):
        # Retain the established six-close transfer, checkpoints and the losing-add veto.
        ordinary = super()._promote(bar, gross)
        if (ordinary or bar.frequency not in UPPER or not 3 <= self.safe < 6 or self.pending
                or gross <= 0 or self._context.counter):
            return ordinary
        held = self.state.exit_state
        upper = self._prior_upper(bar)
        if not (upper and upper.supports_holding and held.basis_since < upper.bar_end
                <= upper.confirmed_at < bar.end):
            return None
        pair = self.physical.pair(upper.frequency, upper.bar_end)
        if not pair:
            return None
        prev, cur = pair
        check(cur.contract == prev.contract == bar.contract and cur.product == prev.product == bar.product
              and prev.known_at < cur.end and cur.known_at == upper.confirmed_at, 'EARLY_PHYSICAL')
        approval = HandoverApproval(f'{VERSION}:early:{bar.source}', held.position_id, bar.product, bar.contract,
                                    bar.frequency, upper.frequency, upper.bar_end, bar.known_at)
        self.book.apply(holding.base.p9.ManagementHandover(approval, upper))
        period = self.book.management_period(bar.contract)
        check(period.handover_evidence_id == approval.evidence_id
              and period.active_since == bar.known_at and period.active_frequency == upper.frequency, 'EARLY_BOOK')
        self.state = replace(self.state, period=period,
                             exit_state=change_basis(held, upper.frequency, period.active_since))
        self.safe = self.completed = 0
        return dict(active_frequency=upper.frequency, active_since=period.active_since.isoformat(),
                    evidence=approval.evidence_id, upper_end=upper.bar_end.isoformat(),
                    early=dict(basis_since=held.basis_since.isoformat(), known_at=cur.known_at.isoformat(),
                               source=cur.source, previous=prev.source, previous_ema=str(prev.ema),
                               ema=str(cur.ema), close=str(cur.close), dif=str(cur.dif), dea=str(cur.dea)))


def verify_early(body):
    """Reconcile real changes of basis; never pass a three-close decision off as six."""
    selected = {(a['contract'], AT(a['at'])): a for a in body['applications'] if a['status'] == 'QUEUED'}
    events = [(AT(f['native_fill_at']), 0, f) for f in body['native_fills']]
    events.extend((AT(m['at']), 1, m) for m in body['management'])
    count = size = 0
    history = []
    for at, managed, row in sorted(events, key=lambda v: v[:2]):
        if not managed:
            if not size:
                key, side, since = row['contract'], row['direction'], at
                initial = selected[key, AT(row['signal_bar_end'])]
                freq = initial['frequency']
                history = []
            size += row['quantity'] if row['position_effect'] == 'OPEN' else -row['quantity']
            check(size >= 0 and key == row['contract'] and side == row['direction'], 'EARLY_FILL')
            continue
        check(size and (key, side, size, freq) == (row['contract'], row['side'], row['quantity'], row['frequency'])
              and bool(row['handover']) == (row['status'] == 'HANDOVER'), 'EARLY_POSITION')
        if 'safe' in row:
            history.append(row)
        transfer = row['handover']
        if not transfer:
            continue
        end, effective = AT(transfer['upper_end']), AT(transfer['active_since'])
        check(not initial['counter'] and not row['counter'] and not row['reasons'] and D(row['gross']) > 0
              and transfer['active_frequency'] == UPPER[freq] and since < end < at < effective, 'EARLY_CLOCK')
        detail = transfer.get('early')
        if detail:
            sign = 1 if side == 'LONG' else -1
            check(3 <= row['safe'] < 6 and len(history) >= 3 and AT(detail['basis_since']) == since
                  and end <= AT(detail['known_at']) < at and detail['previous'] and detail['source']
                  and transfer['evidence'].startswith(VERSION + ':early:')
                  and all(sign * (D(detail[a]) - D(detail[b])) > 0
                          for a, b in (('close', 'ema'), ('ema', 'previous_ema'), ('dif', 'dea')))
                  and all(m['safe'] == row['safe'] - i and not m['previous_breach'] and not m['reasons']
                          for i, m in enumerate(reversed(history[-3:]))), 'EARLY_EVIDENCE')
            count += 1
        else:
            check(row['safe'] >= 6, 'EARLY_UNPROVEN')
        freq, since, history = transfer['active_frequency'], effective, []
    return count


def confirm(part, minutes, key, frequency, first, at, signal_at):
    """Course 001/010. Retest the broken level, not necessarily the much slower EMA.

    Only the four comparison bars may precede today's trading day. Every bar
    must have an owned, completed endpoint in this exact physical segment.
    """
    signal = AT(signal_at) if isinstance(signal_at, str) else signal_at
    side, day = first.side, str(first.trading_day)
    proof = dict(version=VERSION, at=at.isoformat(), contract=key, frequency=frequency, side=side,
                 trading_day=day, signal_at=signal.isoformat(), fill_at=first.fill_at.isoformat(),
                 breakout=None, pullback=None, rebreak=None)

    def reject(reason):
        return dict(proof, allow=False, reason=reason)

    if not (first.contract == part.contract == key and side in ('LONG', 'SHORT') and frequency in UPPER
            and first.action == 'OPEN' and first.quantity > 0 and signal < first.fill_at < at):
        return reject('FIRST_FILL')
    today = add._prefix(part, frequency, at, day)
    if not today:
        return reject('UNVERIFIED_DAY_PREFIX')
    offset = next((i for i, r in enumerate(today) if AT(r['bar_end']) == signal), None)
    if offset is None or AT(today[offset]['confirmed_at']) >= first.fill_at:
        return reject('SIGNAL_CLOCK')
    if len(today) - offset < 3:
        return reject('TOO_FEW_HELD_BARS')
    ends = part.ends[frequency]
    index = bisect_left(ends, signal)
    if index < 4:
        return reject('LOOKBACK')
    frame = part.data[frequency][index-4:index] + today[offset:]
    for i, r in enumerate(frame):
        if not (r['epoch'] == today[-1]['epoch'] and r['phase'] == 'OWNED' and r['completed'] is True
                and r['source'] and r['factor_ready'] and r['quality'] == 'VERIFIED'
                and AT(r['bar_end']) == ends[index-4+i] <= AT(r['confirmed_at'])
                and (i == len(frame)-1 or AT(r['confirmed_at']) < AT(frame[i+1]['bar_end']))
                and r['trading_day'] <= day and add._terminal(minutes, part, r)):
            return reject('UNVERIFIED_ENDPOINT')
    sign = 1 if side == 'LONG' else -1
    near, far, extreme = ('high', 'low', max) if sign == 1 else ('low', 'high', min)
    for i in range(4, len(frame)-2):
        r = frame[i]
        if i != 4 and AT(r['bar_end']) <= first.fill_at:
            continue
        level = extreme(D(x[near]) for x in frame[i-4:i])
        if sign * (D(r['close']) - level) > 0:
            origin = D(r[far])
            proof['breakout'] = dict(add._point(r), prior_four=str(level), origin=str(origin),
                                     references=[x['source'] for x in frame[i-4:i]])
            break
    else:
        return reject('NO_FIRST_BREAK')
    for j in range(i, len(frame)):
        r = frame[j]
        close, edge = D(r['close']), D(r[far])
        if direction(side, close, r['ema']) != 'ALIGNED':
            return reject('EMA_POSITION')
        if sign * (D(str(r['dif'])) - D(str(r['dea']))) <= 0:
            return reject('MACD_INTERRUPTED')
        if j == i:
            continue
        if sign * (edge - origin) < 0:
            return reject('ORIGIN_BROKEN')
        if sign * (close - level) < 0:
            return reject('LEVEL_LOST')
        retreat = sign * (close - D(frame[j-1]['close'])) < 0
        touch = sign * (edge - level) <= 0
        if (not proof['pullback'] and j < len(frame)-1 and first.fill_at < AT(r['bar_end'])
                and (retreat or touch)):
            proof['pullback'] = dict(add._point(r), edge=str(edge), retreat=retreat, touch=touch)
    if not proof['pullback']:
        return reject('NO_HELD_PULLBACK')
    prev, cur = today[-2:]
    high = extreme(D(x[near]) for x in today[:-1])
    old, new = add._terminal(minutes, part, prev), add._terminal(minutes, part, cur)
    evidence = proof['rebreak'] = dict(add._point(cur), prior_day_extreme=str(high),
                                       previous_at=prev['bar_end'], previous_ema=str(prev['ema']),
                                       volume=str(cur['volume']), previous_volume=str(prev['volume']),
                                       previous_minute=old.source_identity, minute=new.source_identity)
    if sign * (D(cur['close']) - high) <= 0:
        return reject('NO_DAY_BREAK')
    if direction(side, cur['ema'], prev['ema']) != 'ALIGNED':
        return reject('EMA_SLOPE')
    if not D(cur['volume']) > D(prev['volume']) >= 0:
        return reject('VOLUME_NOT_UP')
    if old.open_interest is None or new.open_interest is None:
        return reject('OI_MISSING')
    evidence.update(previous_oi=str(old.open_interest), oi=str(new.open_interest))
    if not new.open_interest > old.open_interest >= 0:
        return reject('OI_NOT_UP')
    return dict(proof, allow=True, reason='PASS')


class Policy(execution.Policy):
    def __init__(self, uid, specs, physical, selected, ticks, points, arm):
        super().__init__(uid, specs, physical, selected, ticks, points, arm)
        self.evolve_arm = arm
        manager = {'protect': Protect, 'early': Early}.get(arm)
        if manager:
            self.managers = {k: manager(p, self.book, self.managed, 'daily', points[k])
                             for k, p in physical.items()}


class Leg(execution.Leg):
    def drive(self, minute, active, rolling):
        policy = self.manager.policy
        if policy.evolve_arm != 'add':
            return super().drive(minute, active, rolling)
        DatedLeg.drive(self, minute, active, rolling)
        key, at = self.contract, minute.end
        if (not active or rolling or self.pending or self.orders or self.manager.changed_at == at
                or not self.witness.quantity() or at + 2 * execution.baseline.p9.MINUTE > minute.session.end):
            return
        request = execution.baseline.add_request(policy, key, at)
        if not request:
            return
        book, manager = policy.book, policy.managers[key]
        pos, ctx = book.positions[key], manager._context
        first, = book.round_legs[key]
        freq = book.plans[pos.position_id][0].frequency
        check(ctx.position_id == pos.position_id == first.decision_id, 'EVOLVE_PARENT')
        if ctx.counter or ctx.light:
            review = dict(allow=False, reason='COUNTER' if ctx.counter else 'LIGHT',
                          at=at.isoformat(), contract=key)
        else:
            args = manager.physical, self.manager.minutes, key, freq, first, at, ctx.through
            review = dict(confirm(*args), prior_reason=add.confirm(*args)['reason'])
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


class Run(execution.Run):
    leg_type = Leg
