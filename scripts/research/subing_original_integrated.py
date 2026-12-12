"""Joint offline replay of the two previously opened JM2605 tapes.

Only the historical *research* account accepts intents. No execution adapter.
Both unobserved owner inputs and simulated controls are explicit on each row.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
import subprocess
import sys

from guiyi_quant import subing_original_break_sequence as holding
from guiyi_quant import subing_original_discipline as discipline
from guiyi_quant import subing_original_sizing as sizing
from guiyi_quant.subing_original_period_sequence import StandingEvidence
from scripts.research import subing_original_clock_check as clock
from scripts.research import subing_original_discipline as ledger
from scripts.research import subing_original_period_sequence as periods


c = clock.c
ROOT = periods.ROOT
PROTOCOL = 'ccb55e9b883e2f6f9856bd172067e47b102d0458c2675e3cbd0cf8ddf2698d39'
CONTRAST = '0a55acf68bb974992bd3a58a6b41707183b08b4a4a385352091f65c76d071423'
POLICY = 'jm2605-offline-combined-11-v1'
OUTPUT = ROOT / 'output/subing-original-integrated-11/joint-v2'
TICK = c.blind.TIME_TICK
DT = datetime.fromisoformat
D = Decimal
UNKNOWN = ('OWNER_INITIAL_TECHNICAL_STOP', 'OWNER_LOSS_BUDGET', 'OWNER_STREAK_STATE')
SAMPLES = {
    'training-base': '38088912b2dd711a61d2913e887655aff06f50e4cce4d56cccc772de4f43000f',
    'development-base': '838004c3e6b8f3b13a26d9f6748aca685aafb383483f3179f2d870189e687960',
    'development-daily_cap': '9290ac52b673edd682f395a5c5c5985a10bfe6d6e8cda8b9860df0e33e786f71',
    'development-trade_cap': '76a3063a9a671f870f3ab03d53e5b21248d6287e1f73933c7525d083f805d0eb',
}


def inputs(name, *, contrast=False):
    if name not in SAMPLES:
        raise ValueError('JOINT_UNREGISTERED_SAMPLE')
    sample, scenario = name.split('-')
    clock.inputs.old.read(ROOT / 'docs/research/subing-original-integrated-protocol.md', PROTOCOL)
    if contrast:
        clock.inputs.old.read(ROOT / 'docs/research/subing-original-period-contrast.md', CONTRAST)
    model, rows, since, through, hashes, raw, days = clock.data(sample)
    _, _, sessions = c._scope(rows, since, through, days)
    expected, candidates, _ = c._decision_rows(rows, since, hashes)
    c._validate_overlapping_bars(expected, [c.blind.recorded_minute(row) for row in raw], sessions)
    warm, events = clock.frames(rows, since, raw, days)
    # Only the known session calendar is shared with the prefix worker.
    windows = [{key: item[key] for key in ('day', 'status', 'contract', 'rank1', 'sessions', 'source_sha256')}
               for item in days]
    return dict(model=c.entry.entry_model_payload(model), warm=warm, since=str(since), through=str(through),
                run_id=POLICY + ('-contrast-' if contrast else '-') + name,
                scenario=scenario, windows=windows, contrast=contrast), events, candidates


def _day_focus(observations):
    return tuple(row for row in observations if not (
        row.fact.role == 'EMA_SIDE' and row.fact.frequency in ('30m', '60m')))


def _record_fills(account, state, batch):
    """Apply one complete market clock, then reconcile the JM strategy cursor."""
    start, prior = len(account.fills), len(account.order_events)
    if not isinstance(batch, c.MinuteBatch):
        raise ValueError('JOINT_REQUIRES_MARKET_BATCH')
    account.apply(batch)
    for event in account.order_events[prior:]:
        if (state.pending_entry and event.decision_id == state.pending_entry.decision_id
                and event.status in ('REJECTED', 'EXPIRED', 'CANCELLED')):
            state = c.apply_entry_cancellation(state, event)
    for fill in account.fills[start:]:
        state = holding.apply_jm_research_fill(state, fill)
    pending = account.pending_exits.get(c.blind.CONTRACT)
    if pending is not None and (not state.exit_state or state.exit_state.pending != pending):
        state = c.apply_account_protection(state, pending)
    owned = account.positions.get(c.blind.CONTRACT)
    if (state.quantity != (owned.quantity if owned else 0)
            or (state.exit_state.pending if state.exit_state else None) != pending):
        raise ValueError('JOINT_HOLDING_LEDGER_DRIFT')
    return state


def _protect(account, state, minute, frequency, pair, point):
    at = minute.execution.bar.bar_end
    context = tuple({**r, 'ema21': r['ema']} for r in pair)
    bar = c.blind.technical_observation(context, frequency, at + TICK)
    options = dict(previous_close=D(pair[0]['close']), structure_point=point)
    floating = mark = None
    if frequency == '30m':
        options['active_bar_started_at'] = max(c.end(pair[0]), minute.execution.bar.session_open_at)
        if c.blind.CONTRACT not in account.unproven_marks:
            floating = sum((minute.execution.bar.close - lot.price) * lot.quantity * minute.execution.facts.multiplier
                           for lot in account.positions[c.blind.CONTRACT].lots)
            mark = minute.received_at
    frame = c.DecisionFrame(at + TICK, exit=bar, gross_floating=floating, mark_at=mark)
    step = holding.advance_jm_research(state, frame, **options).decision
    if step.status == 'EXIT_INTENT':
        account.apply(c.SubmitExit(step.exit))
    return step.state, dict(bar_end=at, frequency=frequency, close=bar.close, ema21=bar.ema21,
                            previous_low=bar.previous_low, quantity=step.state.quantity, **c.blind.decision_view(step))


class JointStream(clock.ResearchStream):
    def __init__(self, settings):
        super().__init__(settings)
        start = DT(settings['windows'][0]['sessions'][0]['start']) - timedelta(days=1)
        self.windows = ledger._windows(settings['windows'], start)
        self.contrast = settings['contrast']
        self.calendar = []
        for day, proof in sorted(self.windows.items()):
            sessions = tuple(c.SessionWindow(p.start, p.end) for p in proof)
            ends = {f: set(c.expected_intraday_ends(sessions, f)) for f in c.FREQS}
            ends['1d'] = {sessions[-1].end}
            self.calendar.extend((at, str(day), {f for f in ends if at in ends[f]})
                                 for at in c.expected_intraday_ends(sessions, '1m'))
        self.budget = discipline.DailyBudget(self.account.run_id, self.account.policy.day_loss_limit,
                                             discipline.EQUITY_NET, start, 'RESEARCH_DAY_LIMIT_ONLY')
        self.discipline = discipline.initial_state(self.account.run_id)
        self.prior_days = dict(zip(sorted(self.windows)[1:], sorted(self.windows)[:-1], strict=True))
        self.periods = []

    def _factors(self, at, day):
        bars, daily = self.series['15m'], self.series['1d']
        if len(daily.bars) != 3 or c.end(daily.bars[-1]) >= at or daily.bars[-1]['trading_day'] >= str(day):
            raise ValueError('JOINT_AS_OF_CONTEXT')
        facts = c._to_market(dict(context=list(bars.bars), daily_context=list(daily.bars),
                                  cutoff=bars.bars[-1]['bar_end']),
                             {'15m.json': bars.source, '1d.json': daily.source})
        if facts.cross.bar_end != at or facts.cross.confirmed_at > at or facts.trading_day != str(day):
            raise ValueError('JOINT_AS_OF_SIGNAL')
        return facts

    def _review(self, released, minute):
        day, at = self.account.day, self.last
        old = tuple(periods._ema(f, s.bars[-1], {f+'.json': s.source}) for f, s in self.series.items())
        actual, crosses, points = [], [], {}
        for f in clock.FREQUENCIES:
            if f not in released or f == '1d':
                continue
            series = self.series[f]
            points[f] = series.step(released[f])
            actual.append(periods._ema(f, series.bars[-1], {f+'.json': series.source}))
            cross = periods._cross(f, *list(series.bars)[-2:], {f+'.json': series.source})
            if cross:
                crosses.append(cross)
        fact = forecast = standing = None
        entries = []
        if any(x.fact.frequency == '15m' and x.fact.side == 'LONG' for x in crosses):
            fact = self._factors(at, day)
            forecast = c.entry.evaluate_learned_entry(self.model, fact, as_of=at)
            if forecast.counterfactual or forecast.intent is not None:
                raise ValueError('JOINT_UNSAFE_FORECAST')
            if forecast.status == 'OPEN':
                series = self.series['15m']
                entries.append(periods._fact('15m', series.bars[-1], {}, 'LONG', 'INDEPENDENT_ENTRY',
                                             source_ref=f'{self.model.model_sha256}:{at.isoformat()}'))
                if fact.local_shape in ('STANDING_ABOVE_RISING', 'JUST_RECLAIMED'):
                    finding = ('ESTABLISHED_ABOVE_RISING_EMA' if fact.local_shape == 'STANDING_ABOVE_RISING'
                               else 'JUST_RECLAIMED')
                    standing = StandingEvidence('jm', 'JM2605', '15m', at, at, series.source, finding)
        # A concurrent daily close never enters the 15m classifier's lookback.
        if '1d' in released:
            daily = self.series['1d']
            daily.step(released['1d'])
            actual.append(periods._ema('1d', daily.bars[-1], {'1d.json': daily.source}))
            cross = periods._cross('1d', *list(daily.bars)[-2:], {'1d.json': daily.source})
            if cross:
                crosses.append(cross)
        before = self.state
        active = before.period.active_frequency if before.period else None
        if active in points:
            self.state, row = _protect(self.account, before, minute, active,
                                       list(self.series[active].bars)[-2:], points[active])
            self.trace.append(row)
            if row['status'] == 'EXIT_INTENT':
                entries.append(periods._fact(active, self.series[active].bars[-1], {}, 'LONG', 'EXIT_ONLY',
                                             source_ref=self.state.exit_state.pending.intent_id))
        if not crosses and active not in points:
            return None
        # A handover becomes effective after this close. New obligations are visible now.
        basis = (replace(before, exit_state=self.state.exit_state)
                 if self.state.exit_state and self.state.exit_state.pending else before)
        observations = (*old, *actual, *crosses, *entries)
        scope = dict(
            as_of=at + TICK, trading_day=day,
            prior_trading_day=self.prior_days.get(day), scope=periods.JM_SCOPE, standing=standing,
            prior_endpoints=tuple((at, x.fact.frequency, x.fact.bar_end) for x in old if x.fact.frequency in ('30m', '60m')),
        )
        result = periods.evaluate_period_sequence(basis, observations, **scope)
        chosen = result
        if self.contrast and forecast and forecast.status == 'OPEN':
            chosen = periods.evaluate_period_sequence(basis, _day_focus(observations), **scope)
        self.periods.append(dict(at=at, entry=result.entry.status, reasons=result.entry.reasons,
                                 selected=chosen.entry.status, selected_reasons=chosen.entry.reasons,
                                 active=active, management=result.management, conflicts=result.conflicts,
                                 warnings=[x.frequency for x in result.lower_period_warnings],
                                 crosses=[(x.frequency, x.side) for x in result.crosses],
                                 background=[(x.signal.frequency, x.frequency, x.relation,
                                              x.prior.bar_end if x.prior else None) for x in result.comparisons]))
        return (fact, forecast, chosen) if fact else None

    def _simulate(self, selection, minute, review):
        fact, forecast, result = selection
        at, day = self.last, self.account.day
        row = dict(bar_end=at, day=day, signal=asdict(forecast), context=fact.regime,
                   height=fact.cross.height_points, actual=fact.actual_volume, previous=fact.previous_volume,
                   period=result.entry.status, reasons=result.entry.reasons, discipline=review.status,
                   quantity_before=self.state.quantity, owner_risk_missing=UNKNOWN, owner_order=False)
        self.candidates.append(row)
        if self.state.quantity or self.state.pending_entry or self.account.pending_exits:
            row['applied'] = 'EXISTING_POSITION_OR_ORDER'
        elif forecast.status != 'OPEN':
            row['applied'] = forecast.status
        elif self.state.as_of is not None and self.state.as_of >= at:
            row['applied'] = 'ACCOUNT_EVENT_AT_SIGNAL_CLOCK'
        elif result.entry.status != 'RECHECK_ENTRY':
            row['applied'] = 'WAIT_PERIOD_EVIDENCE'
        elif (review.status not in ('WAIT_RISK_FACTS', 'SESSION_CLOSED_OR_AT_BOUNDARY')
              or self.account.day_halted or review.daily_loss is None or review.approved_budget is None
              or review.daily_loss >= review.approved_budget):
            row['applied'] = 'RESEARCH_HALT'
        else:
            # These *historical simulation* terms never enter the original owner-risk reading.
            if not result.entry.entry_for_review or result.entry.entry_for_review.bar_end != at:
                raise ValueError('JOINT_ENTRY_IDENTITY')
            probe = sizing.TechnicalStop('JM2605', '15m', 'LONG', fact.cross.close - c.blind.RISK_PROBE,
                                         at, at, 'RESEARCH_ADMISSION_PROBE_ONLY')
            limit = sizing.RiskBudget(self.account.policy.trade_risk_limit, day, self.budget.approved_at,
                                       'RESEARCH_TRADE_CAP_ONLY')
            plan = sizing.plan_position(
                contract='JM2605', frequency='15m', side='LONG', trading_day=day, decision_at=at + TICK,
                entry_reference=fact.cross.close, multiplier=minute.execution.facts.multiplier,
                budget=limit, stop=probe,
            )
            row['research_plan'] = asdict(plan)
            if plan.nominal_size.quantity < c.blind.OPEN_LOTS:
                row['applied'] = 'RESEARCH_SIZE_LIMIT'
                return
            identity = f'{self.account.run_id}:SIMULATION_ONLY:{at.isoformat()}'
            row['simulation_queue'] = ('NEXT_SESSION_ONLY' if review.status == 'SESSION_CLOSED_OR_AT_BOUNDARY'
                                       else 'NEXT_EXECUTABLE_MINUTE_ONLY')
            intent = c.EntryIntent(identity, 'jm', 'JM2605', 'LONG', at + TICK, '15m', at, day)
            self.state, row['applied'] = c._open(self.account, self.state, intent, fact.cross.close)
            row['simulation_only_intent_id'] = identity

    def step(self, event):
        timestamp, day, raw, released = event
        minute = c.blind.recorded_minute(raw)
        bar = minute.execution.bar
        at = DT(timestamp)
        if (self.count >= len(self.calendar) or self.calendar[self.count] != (at, day, set(released))
                or not minute.active_rank1 or bar.physical_contract != 'JM2605' or bar.product != 'jm'
                or day != str(bar.trading_day) or bar.bar_end != at or minute.received_at != at
                or minute.facts_known_at > at or not self.since <= day <= self.through
                or (self.last is not None and self.last >= at)
                or (self.last is None and any(c.end(s.bars[-1]) > bar.session_open_at for s in self.series.values()))
                or not released.keys() <= self.series.keys()
                or any(c.end(r) != at or r['trading_day'] != day for r in released.values())):
            raise ValueError('JOINT_SOURCE_TIMING')
        self.last = at
        order_count = len(self.account.order_events)
        self.state = _record_fills(self.account, self.state, c.MinuteBatch((minute,)))
        selection = self._review(released, minute) if released else None
        control = ledger._event(self.account, self.windows, self.budget, at + TICK, f'{self.account.run_id}:{timestamp}')
        review = discipline.advance(self.discipline, control)
        self.discipline = review.state
        if selection:
            self._simulate(selection, minute, review)
        self.count += 1
        self.path = clock.DIGEST((self.path, timestamp, self.state.quantity, self.account.valuation(),
                                 self.account.day_start, len(self.account.fills), len(self.account.order_events),
                                 review.status, review.daily_loss, self.discipline.pending_exits))
        tags = set()
        if self.state.pending_entry:
            tags.add('OPEN_PENDING')
        if self.state.quantity:
            tags.add(f'HOLD_{self.state.quantity}')
            tags.add(self.state.period.active_frequency)
            pending = self.state.exit_state.pending
            if pending:
                tags.add(pending.action + '_PENDING')
        for order in self.account.order_events[order_count:]:
            if order.status in ('UNFILLED', 'REJECTED'):
                tags.add(order.reason)
            if order.status == 'FILLED':
                tags.add(order.reason + '_FILLED')
        if self.account.day_halted:
            tags.add('DAILY_HALT')
        if selection:
            tags.add(self.candidates[-1]['applied'])
        novel = tags.difference(self.first)
        if novel:
            digest = self.fingerprint()
            for tag in sorted(novel):
                self.first[tag] = (self.count, timestamp, digest)

    def fingerprint(self):
        return clock.DIGEST(c._wire((super().fingerprint(), self.periods, asdict(self.discipline))))


def _compare(stream, original, expected):
    if [x['bar_end'] for x in stream.candidates] != sorted(expected):
        raise ValueError('JOINT_CROSS_DISAGREEMENT')
    differences = []
    for actual, old in zip(stream.candidates, original['candidates'], strict=True):
        at = actual['bar_end']
        classified = c.entry.evaluate_learned_entry(stream.model, expected[at], as_of=at)
        if (DT(old['bar_end']) != at or c._wire(actual['signal']) != old['signal']
                or asdict(classified) != actual['signal']):
            raise ValueError(f'JOINT_MODEL_DISAGREEMENT {at}')
        if (actual['applied'], actual['quantity_before']) != (old['applied'], old['quantity_before']):
            differences.append(dict(at=at, before=old['applied'], after=actual['applied'],
                                    quantity_before=old['quantity_before'], quantity_now=actual['quantity_before']))
    def signature(f):
        return (DT(str(f['fill_at'])), f['action'], f['quantity'], D(f['price']), D(f['fee']))
    old = [signature(f) for f in original['fills']]
    new = [signature(asdict(f)) for f in stream.account.fills]
    return dict(changes=differences, previous_fills=len(old), current_fills=len(new),
                common_fills=len(set(old) & set(new)), first_fill_divergence=next((
                    i for i in range(max(len(old), len(new))) if old[i:i+1] != new[i:i+1]), None))


def _worker():
    stream = JointStream(json.loads(sys.stdin.buffer.readline()))
    for batch in sys.stdin.buffer:
        for row in json.loads(batch):
            stream.step(row)
        print(stream.fingerprint(), flush=True)


def verify_prefixes(settings, events, cuts):
    # The child cannot see subsequent data until it has reproduced this prefix.
    with subprocess.Popen([sys.executable, '-B', '-m', 'scripts.research.subing_original_integrated', '--worker'],
                          cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as child:
        prior = 0
        try:
            child.stdin.write(json.dumps(settings).encode() + b'\n')
            for position, expected in sorted(cuts.items()):
                child.stdin.write(json.dumps(events[prior:position]).encode() + b'\n')
                child.stdin.flush()
                if child.stdout.readline().decode().strip() != expected:
                    raise ValueError(f'JOINT_PREFIX_OR_END_STATE_DRIFT {position}')
                prior = position
        finally:
            child.stdin.close()
        if child.wait() or prior != len(events):
            raise ValueError('JOINT_REPLAY_INCOMPLETE')


def run(name, *, verify=True, contrast=False):
    settings, events, expected = inputs(name, contrast=contrast)
    stream = JointStream(settings)
    for event in events:
        stream.step(event)
    account = stream.account
    previous = json.loads(clock.inputs.old.read(ledger.CLOCK_REPORTS / 'verified-v2' / (name + '.json'), SAMPLES[name]))
    comparison = _compare(stream, previous['report'], expected)
    cuts = {p: d for p, _, d in stream.first.values()}
    final = stream.fingerprint()
    cuts[len(events)] = final
    if verify:
        verify_prefixes(settings, events, cuts)
    return c._wire(dict(
        name=name, policy=POLICY, protocol=PROTOCOL, model=stream.model.model_sha256, minute_count=len(events),
        contrast=CONTRAST if contrast else None, run=account.run_id, reference_sha256=SAMPLES[name],
        account_policy=asdict(account.policy), account_sha256=c._account_check(account, len(account.tape)//2),
        source=clock.inputs.old.INDEX if name == 'training-base' else clock.SOURCE,
        sample_role='OPENED_ONLY_NOT_OOS', owner_risk_missing=UNKNOWN, research_lots=c.blind.OPEN_LOTS,
        probe=c.blind.RISK_PROBE, original_authorized_orders=0, independent_score=None,
        actions=Counter(x['applied'] for x in stream.candidates), periods=stream.periods, candidates=stream.candidates,
        holding_trace=stream.trace, orders=[asdict(x) for x in account.order_events],
        fills=[asdict(x) for x in account.fills], projection=c.journal.projection(account),
        pending_exits=sorted(account.pending_exits), remaining=stream.state.quantity,
        path=stream.path, final=final, checkpoints=stream.first, verified_prefixes=len(cuts) if verify else 0,
        comparison=comparison,
    ))


def replay():
    return {('contrast-' if contrast else '') + name: run(name, contrast=contrast)
            for contrast in (False, True) for name in SAMPLES}


if __name__ == '__main__':
    if sys.argv[1:] == ['--worker']:
        _worker()
    elif not sys.argv[1:]:
        results = replay()
        OUTPUT.mkdir(parents=True, exist_ok=True)
        for key, result in results.items():
            raw = c.blind.encoded(result)
            path = OUTPUT / (key + '.json')
            if not path.exists():
                c.blind.publish(path, raw)
            if path.read_bytes() != raw:
                raise ValueError('JOINT_REPORT_DRIFT')
            print(key, sha256(raw).hexdigest(), result['actions'], result['comparison']['current_fills'])
    else:
        raise SystemExit('unexpected joint replay argument')
