"""Experimental 60m trend exits. Decisions see only the current verified prefix and filled lots."""
from bisect import bisect_left
from decimal import Decimal as D

from scripts.research import subing_carry_holding as carry
from scripts.research.subing_course_market import AT, check

HARVEST = 'QUALITY_FAST_GAIN_REDUCE_ONE'


def continuation(physical, bar, held):
    """Only the latest of three consecutive daily closes must postdate this position."""
    ends = physical.ends.get('1d', ())
    stop = bisect_left(ends, bar.end)
    if stop < 3 or ends[stop - 1] <= held.basis_since:
        return None
    days = physical.data['1d'][stop - 3:stop]
    if days[-1]['phase'] != 'OWNED' or days[-1]['epoch'] is None:
        return None
    sign = 1 if held.side == 'LONG' else -1
    for i, day in enumerate(days, stop - 3):
        end = ends[i]
        cutoff = bar.end if i == stop - 1 else ends[i + 1]
        if not (day['completed'] and day['quality'] == 'VERIFIED' and day['factor_ready']
                and day['source'] and day['epoch'] == days[-1]['epoch'] and AT(day['bar_end']) == end
                and end <= AT(day['confirmed_at']) < cutoff
                and sign * (D(str(day['close'])) - D(str(day['ema']))) > 0
                and sign * (D(str(day['dif'])) - D(str(day['dea']))) > 0):
            return None
    return [{k: row[k] for k in ('bar_end', 'confirmed_at', 'source')} for row in days]


class Manager(carry.Manager):
    _harvested = None
    _days = None

    def _protection(self, bar, gross, cross):
        hard, soft = super()._protection(bar, gross, cross)
        ctx = self._context
        if (self.arm != 'harvest' or bar.frequency != '60m' or self._route() != 'TREND'
                or self.state.period.handover_evidence_id is not None or self.basis_bars >= 3
                or self._harvested == ctx.through or self.state.quantity < 2 or ctx.target is None
                or hard or soft or self.pending or gross <= 0 or self._losing_add(bar.end, bar.close)):
            return hard, soft
        # A new soft reason would preempt the normal reverse-cross reduction.
        sign = 1 if self.state.exit_state.side == 'LONG' else -1
        prev, current = self.physical.pair(bar.frequency, bar.end)
        check(prev.known_at < bar.end and current.source == bar.source, 'HARVEST_CLOCK')
        if (cross == ('DEATH' if sign == 1 else 'GOLDEN')
                or sign * (bar.close - (prev.low if sign == 1 else prev.high)) < 0):
            return hard, soft
        lots = self.book.positions[bar.contract].lots
        if carry.parent.holding.favorable(lots, sign, bar.close, ctx.target):
            return None, HARVEST
        return hard, soft

    def _promote(self, bar, gross):
        if self._route() != 'TREND':
            return super()._promote(bar, gross)
        if (self.arm != 'handover' or bar.frequency != '60m' or self.safe < 6 or self.pending
                or gross <= 0 or self._context.counter or self._losing_add(bar.end, bar.close)):
            return None
        evidence = continuation(self.physical, bar, self.state.exit_state)
        if not evidence:
            return None
        # Delegate the original EMA slope, actual transfer and effective time to the existing book.
        transfer = super()._promote(bar, gross)
        if transfer:
            check(transfer['active_frequency'] == '1d' and AT(transfer['upper_end']) == AT(evidence[-1]['bar_end']),
                  'QUALITY_UPPER')
            self._days = evidence
        return transfer

    def _record(self, at, freq, handover=None, **detail):
        if self._days:
            check(handover and self._days[-1]['source'], 'QUALITY_DAYS')
            detail['quality_days'], self._days = self._days, None
        if self.pending and self.pending.reasons == (HARVEST,):
            self._harvested = self._context.through
        super()._record(at, freq, handover, **detail)


def build(inputs, points, snap, events, chosen):
    paths = carry.routes(events, chosen)
    run = carry.parent.build(inputs, points, snap, events, chosen)
    policy = run.policy
    for key, part in inputs[-1].items():
        manager = Manager(part, policy.book, policy.managed, 'daily', points[key])
        manager.arm = snap['arm']
        manager.paths = paths.get(key, {})
        manager.trials = policy.managers[key].trials
        check(manager.trials == {at for at, path in manager.paths.items() if path == 'TACTICAL'}, 'QUALITY_TRIAL')
        policy.managers[key] = manager
    return run
