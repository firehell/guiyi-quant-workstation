"""Offline tactical trials. Keep day direction, risk and native settlement intact."""
from datetime import date, datetime
from functools import partial

from scripts.research import subing_entrylab_holding as lab
from scripts.research import subing_relearn_holding as holding
from scripts.research.subing_course_market import check

AT = lab.AT
VERSION = 'subing_four_intraday_trial_v1'
TAIL = 'TACTICAL_CLEAR_AT_1450'
GUARD = 'TACTICAL_TAIL'
TRAIL_ARMS = ('trail', 'hour')


def _cutoff(day):
    return datetime.combine(day, holding.base.timing.TAIL_CLOCK, holding.base.timing.LOCAL)


def _trials(events, selected):
    """Only the winner at a clock controls the resulting order and position."""
    def key(row):
        return row['contract'], AT(row['at']), row['frequency'], row['side'], row['source']

    passed = {key(e): e for e in events if e['action'] == 'OPEN'}
    trials = {}
    for row in selected:
        event = passed[key(row)]
        if event.get('path') != 'TACTICAL':
            continue
        contract, at = key(row)[:2]
        check(event['light'] is row['light'] is True and row['counter'] is event['facts']['upper']['1d']['against']
              and at < _cutoff(date.fromisoformat(row['day'])) and (contract, at) not in trials,
              'TACTICAL_SELECTION')
        trials[contract, at] = row
    return trials


class _Intraday:
    trials = frozenset()

    def _promote(self, bar, gross):
        if self._context.through in self.trials:
            return None
        return super()._promote(bar, gross)

    def minute_mark(self, minute):
        # Keep P14, genuine daily countertrend and any earlier CLEAR attribution.
        prior = super().minute_mark(minute)
        if (prior or not self.state.quantity or self.pending and self.pending.action == 'CLEAR'
                or self._context.through not in self.trials):
            return prior
        bar = minute.execution.bar
        at, contract = bar.bar_end, self.state.contract
        if at != _cutoff(bar.trading_day):
            return None
        final = self.book._windows[contract, bar.trading_day][-1]
        check(final.start < at < final.end and final.known_at <= at and final.source_identity
              and bar.source_identity and self._context.light and self.state.quantity == 1, 'TACTICAL_SESSION')
        gross = self._gross(minute)
        held = self.state.exit_state
        order = holding.ExitObligation(
            f'{held.position_id}:{TAIL}:{at.isoformat()}', held.position_id, contract,
            'CLEAR', 1, 1, at + holding.base.p9.TICK, (TAIL,), (VERSION, bar.source_identity, final.source_identity))
        self.state = holding.decision.apply_account_protection(self.state, order)
        self._record(at, held.basis_frequency, gross=str(gross))
        return order


class Manager(_Intraday, holding.Manager):
    pass


class Trail(_Intraday, lab.Trail):
    pass


def _guard(leg, native_guard, at):
    native_guard(at)
    for order, child, attempt in leg.orders.values():
        if child['position_effect'] != 'OPEN' or child.get('candidate_guard') or order.is_final():
            continue
        manager = leg.manager.policy.managers[leg.contract]
        if attempt.get('add_to') or AT(attempt['signal_bar_end']) not in manager.trials:
            continue
        if at >= _cutoff(leg.packet.minutes[at].session.day):
            child['candidate_guard'] = GUARD
            leg.env.broker.cancel_order(order)


def build(inputs, points, snap, events, chosen):
    trials = _trials(events, chosen.values())
    run = lab.build(inputs, points, snap, events, chosen)
    policy = run.policy
    kind = Trail if snap['arm'] in TRAIL_ARMS else Manager
    for key, physical in inputs[-1].items():
        manager = kind(physical, policy.book, policy.managed, 'daily', points[key])
        manager.trials = frozenset(at for contract, at in trials if contract == key)
        policy.managers[key] = manager
    # The native constructor already owns the legs. Decorate only this run's
    # affected callbacks, leaving every original rejection ahead of our veto.
    for leg in run.legs:
        if policy.managers[leg.contract].trials:
            leg.guard = partial(_guard, leg, leg.guard)
    return run


def verify(body, bars, arm):
    """Reconcile actual single-lot trials and deadlines, not just signal counts."""
    locked = lab.verify(body, bars, 'trail' if arm in TRAIL_ARMS else 'rules')
    trials = _trials(body['filters'], body['applications'])
    queued = {k: a for k, a in trials.items() if a['status'] == 'QUEUED'}
    out = dict(locked=locked, tactical_selected=len(trials), tactical_queued=len(queued),
               tactical_open=0, tactical_guard=0, tactical_tail=0, tactical_overnight=0)
    for attempt in body['attempts']:
        if attempt['role'] != 'OPEN':
            continue
        entry = queued.get((attempt['contract'], AT(attempt['signal_bar_end'])))
        for child in attempt['orders']:
            guarded = child.get('candidate_guard') == GUARD
            check(not guarded or entry, 'TACTICAL_GUARD_OWNER')
            if entry and not attempt.get('add_to'):
                late = AT(child['candidate_bar_end']) >= _cutoff(date.fromisoformat(entry['day']))
                check(child['quantity'] == 1 and (not guarded or late)
                      and (not late or child.get('candidate_guard') and not child['filled']), 'TACTICAL_GUARD')
                out['tactical_guard'] += int(guarded)

    tape = [(AT(f['native_fill_at']), 0, f) for f in body['native_fills']]
    tape.extend((AT(m['at']), 1, m) for m in body['management'])
    current = None
    for at, managed, row in sorted(tape, key=lambda x: x[:2]):
        if not managed and row['position_effect'] == 'OPEN':
            check(not current, 'TACTICAL_ADD')
            current = queued.get((row['contract'], AT(row['signal_bar_end'])))
            if current:
                deadline = _cutoff(date.fromisoformat(current['day']))
                check(row['quantity'] == 1 and row['direction'] == current['side']
                      and row['trading_day'] == current['day'] and AT(current['at']) < at < deadline,
                      'TACTICAL_OPEN')
                cleared = False
                out['tactical_open'] += 1
            continue
        if not current:
            check(not managed or TAIL not in row['reasons'], 'TACTICAL_EXIT_OWNER')
            continue
        check(row['quantity'] == 1 and row['contract'] == current['contract']
              and (at <= deadline or cleared), 'TACTICAL_BALANCE')
        if not managed:
            out['tactical_overnight'] += int(row['trading_day'] != current['day'])
            current = None
            continue
        check(row['light'] and row['counter'] is current['counter'] and not row['handover']
              and not row.get('checkpoint', {}).get('intent') and row['frequency'] == current['frequency'],
              'TACTICAL_MANAGEMENT')
        if TAIL in row['reasons']:
            check(not row['counter'] and at == deadline and row['status'] == 'CLEAR', 'TACTICAL_TAIL')
            out['tactical_tail'] += 1
        if row['status'] == 'CLEAR':
            cleared = True
    check(not current or cleared, 'TACTICAL_MISSING_CLEAR')
    return out
