"""Exit-only experiments on the frozen probe. No access to later bars, answers or research PnL."""
from scripts.research import subing_evolve_management as existing
from scripts.research import subing_four_holding as parent
from scripts.research.subing_course_market import check

AT = parent.AT
ARMS = ('short_time', 'short_warn', 'trend_time', 'trend_floor', 'trend_early', 'trend_local')
SHORT_STOP = 'SHORT_THIRD_CLOSE_NO_PROFIT'
TREND_STOP = 'TREND_FIFTH_CLOSE_NO_PROFIT'
WARNING = 'SHORT_FIRST_ADVERSE_CLOSE'
BASE = parent.holding.Manager


def decision(arm, path, number, gross, breached, first, transferred):
    if path == 'TACTICAL':
        if arm == 'short_time' and number == 3 and gross <= 0:
            return SHORT_STOP
        if arm == 'short_warn' and first and breached:
            return WARNING
    if arm == 'trend_time' and path == 'TREND' and not transferred and number == 5 and gross <= 0:
        return TREND_STOP
    return None


def routes(events, chosen):
    """A light trend position and a one-lot extension need not be intraday."""
    def key(e):
        return e['contract'], AT(e['at']), e['frequency'], e['side'], e['source']

    approved = {key(e): e for e in events if e['action'] == 'OPEN'}
    result = {}
    for at, e in chosen.items():
        hit = approved[key(e)]
        route = hit['path']
        check(route in ('TACTICAL', 'TREND', 'FAR') and AT(e['at']) == at and e['light'] == hit['light']
              and (route == 'TREND' or e['light']), 'CARRY_SELECTION')
        result.setdefault(e['contract'], {})[at] = route
    return result


class Manager(parent.Manager):
    def _route(self):
        return self.paths[self._context.through]

    def _protection(self, bar, gross, cross):
        hard, soft = super()._protection(bar, gross, cross)
        if hard or self.pending or self.arm not in ('short_time', 'short_warn', 'trend_time'):
            return hard, soft
        path = self._route()
        breached = False
        if self.arm == 'short_warn' and path == 'TACTICAL':
            previous, current = self.physical.pair(bar.frequency, bar.end)
            check(self.state.quantity == 1 and current.source == bar.source
                  and previous.known_at < bar.end, 'CARRY_EXTREME')
            breached = (bar.close < previous.low if self.state.exit_state.side == 'LONG'
                        else bar.close > previous.high)
        return decision(self.arm, path, self.basis_bars + 1, gross, breached, self.episode.breaks == 0,
                        self.state.period.handover_evidence_id is not None), soft

    def _promote(self, bar, gross):
        if self.arm == 'trend_local' and self._route() == 'TREND':
            return None
        return super()._promote(bar, gross)


class Floor(parent.Manager, existing.Protect):
    def _protection(self, bar, gross, cross):
        if self.paths[self._context.through] == 'TREND':
            return super()._protection(bar, gross, cross)
        return BASE._protection(self, bar, gross, cross)


class Early(parent.Manager, existing.Early):
    def _promote(self, bar, gross):
        path = self.paths[self._context.through]
        if path == 'TACTICAL':
            return None
        if path == 'TREND':
            return super()._promote(bar, gross)
        return BASE._promote(self, bar, gross)


def build(inputs, points, snap, events, chosen):
    arm = snap['arm']
    check(arm in ARMS, 'CARRY_ARM')
    paths = routes(events, chosen)
    run = parent.build(inputs, points, snap, events, chosen)
    policy = run.policy
    kind = {'trend_floor': Floor, 'trend_early': Early}.get(arm, Manager)
    for k, part in inputs[-1].items():
        manager = kind(part, policy.book, policy.managed, 'daily', points[k])
        manager.trials = policy.managers[k].trials
        manager.paths = paths.get(k, {})
        manager.arm = arm
        check(manager.trials == {at for at, p in manager.paths.items() if p == 'TACTICAL'}, 'CARRY_TRIAL')
        policy.managers[k] = manager
    return run
