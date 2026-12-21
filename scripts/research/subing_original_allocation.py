"""Continuous Original research replay. Only the frozen classifier supplies entries."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_admission as admission
from guiyi_quant import subing_original_break_ledger as holding
from guiyi_quant import subing_original_discipline as discipline
from guiyi_quant import subing_original_period_sequence as periods
from guiyi_quant import subing_original_ranked_account as ranked
from guiyi_quant import subing_original_short_holding as short
from guiyi_quant import subing_original_sizing as sizing
from guiyi_quant.subing_original import decision, exits
from guiyi_quant.subing_original.account import OpenRequest, ResearchPolicy, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original_feature_review_v2 import ChartScope, CrossChartFacts
from guiyi_quant.subing_original_priority_v2 import HigherDirection
from scripts.research import subing_original_shared_inputs as inputs
from scripts.research import subing_original_shared_replay as baseline
from scripts.research import subing_original_shared_signals as scans

joint, c = baseline.joint, baseline.c
journal = c.journal
DT, DAY = datetime.fromisoformat, date.fromisoformat
ROOT, TICK = joint.ROOT, joint.TICK
OUTPUT = ROOT / 'output/subing-original-allocation-13'
RUN = 'original-admission-13-v1'
POLICY = ResearchPolicy(scans.PRODUCTS)
MODULE = 'scripts.research.subing_original_allocation'
PROTOCOL = 'ea834fa7feb675758624c608a7675be6fbf31e52a6bd11828a66b40a2b664e30'
PREVIOUS = 'ac53a14f90b3f02e91084113e6270bfe2196045faf610e1d8ca4bce9aa910e4d'


def _chart(row):
    value = row['cross']
    result = CrossChartFacts(**{
        **value, 'scope': ChartScope(**value['scope']), 'bar_end': DT(value['bar_end']),
        'confirmed_at': DT(value['confirmed_at']),
        **{k: D(value[k]) if value[k] is not None else None for k in (
            'height_points', 'close', 'height_over_close', 'volume_ratio', 'close_minus_ema21')},
    })
    if (result.scope != ChartScope(row['product'], row['frequency'], row['side'])
            or result.contract != row['contract'] or result.bar_end != DT(row['bar_end'])
            or result.confirmed_at != DT(row['confirmed_at'])):
        raise ValueError('ALLOCATION_CHART_IDENTITY')
    return result


def _fact(state, frequency, series, role='EMA_SIDE', side=None, source=None):
    bar = series.bars[-1]
    end = c.end(bar)
    if role == 'EMA_SIDE':
        diff = D(bar['close']) - D(str(bar['ema']))
        side = 'LONG' if diff > 0 else 'SHORT' if diff < 0 else None
    fact = periods.PeriodFact(state.product, state.contract, frequency, end, end + TICK,
                              source or series.source, side, role)
    return periods.SequenceFact(fact, DAY(bar['trading_day']))


def _jm(state):
    order = state.pending_entry
    if order:
        return (order.product, order.frequency, order.side) == ('jm', '15m', 'LONG')
    return bool(state.period and state.product == 'jm' and state.period.entry_frequency == '15m'
                and state.exit_state.side == 'LONG')


def _independent(signal):
    """An exploratory or equal-volume short is never a second actionable entry."""
    if signal['status'] != 'OPEN' or signal['input_gaps']:
        return False
    if signal['side'] == 'LONG':
        return True
    strict = signal['strict_short']
    if not strict or strict['mode'] != 'ORIGINAL_EVIDENCE' or strict['status'] != 'OPEN_SHORT':
        return False
    evidence = strict['evidence']
    return (evidence['volume_scenario'] == 'ACTUAL' and evidence['cross'] == signal['cross']
            and evidence['actual_volume'] is not None and evidence['actual_volume'] == evidence['evaluated_volume']
            and evidence['evaluated_volume_ratio'] == signal['cross']['volume_ratio'])


class Portfolio:
    def __init__(self, proofs, series):
        self.series = series
        self.proofs = proofs
        self.states = {contract: c.DecisionState(product, contract) for product, contract, _ in series}
        self.shorts, self.highs, self.controls = {}, {}, {}
        self.account = ranked.RankedAccount(RUN, POLICY)
        self.start = min(s.start for days in proofs.values() for _, windows in days.values()
                         for s in windows) - timedelta(days=1)
        self.budget = discipline.DailyBudget(RUN, POLICY.day_loss_limit, discipline.EQUITY_NET,
                                             self.start, 'RESEARCH_DAY_LIMIT_ONLY')
        self.decisions, self.trace, self.checks = [], [], {}
        self.digest, self.count = '0' * 64, 0
        self.halt_pending = False

    def _fills(self, batch):
        acct = self.account
        orders, fills = len(acct.order_events), len(acct.fills)
        acct.apply(batch)
        self.halt_pending = bool(acct.positions) and (self.halt_pending or acct.day_halted)
        for event in acct.order_events[orders:]:
            state = self.states[event.contract]
            if (state.pending_entry and event.decision_id == state.pending_entry.decision_id
                    and event.status in ('REJECTED', 'EXPIRED', 'CANCELLED')):
                self.states[event.contract] = c.apply_entry_cancellation(state, event)
        for fill in acct.fills[fills:]:
            key = fill.contract
            state = self.states[key]
            update = holding.apply_jm_research_fill if _jm(state) else decision.apply_fill
            self.states[key] = state = update(state, fill)
            if fill.side == 'SHORT' and fill.action == 'OPEN':
                # Only completed minutes of the fill trading day strictly before this fill.
                anchor = None
                if prior := self.highs.get((key, fill.trading_day)):
                    high, end, source = prior
                    anchor = short.OpeningDayHigh(state.product, key, fill.decision_id, fill.trading_day,
                                                  end, end, high, source, True)
                self.shorts[key] = short.ShortPosition(state, fill.fill_at, fill.trading_day, anchor)
            elif not state.quantity:
                self.shorts.pop(key, None)
        for key, state in self.states.items():
            pending = acct.pending_exits.get(key)
            if pending is not None and (not state.exit_state or state.exit_state.pending != pending):
                self.states[key] = state = c.apply_account_protection(state, pending)
            owned = acct.positions.get(key)
            if (state.quantity != (owned.quantity if owned else 0)
                    or (state.exit_state.pending if state.exit_state else None) != pending
                    or (state.pending_entry.decision_id if state.pending_entry else None)
                    != (acct.pending_opens[key].decision_id if key in acct.pending_opens else None)):
                raise ValueError('ALLOCATION_LEDGER_CURSOR')
        for m in batch.rows:
            b = m.execution.bar
            k = b.physical_contract, b.trading_day
            prior, _, source = self.highs.get(k, (b.high, None, ''))
            self.highs[k] = max(prior, b.high), b.bar_end, payload_hash((source, b.source_identity, b.high))

    def _control(self, minute):
        a, bar = self.account, minute.execution.bar
        product, at = bar.product, bar.bar_end + TICK
        proof, windows = self.proofs[product][a.day]
        window, = [w for w in windows if w.start < bar.bar_end <= w.end]
        session = discipline.SessionProof(a.day, window.start, window.end, self.start, proof['source_sha256'])
        closed = {f.decision_id for f in a.fills if f.action != 'OPEN'}
        resolved = tuple(sorted({e.decision_id for e in a.order_events
                                 if e.status == 'SUPERSEDED' or e.status == 'FILLED' and e.decision_id in closed}))
        # Ordinary protection belongs to one product. Only a portfolio-wide loss
        # event requires all positions to be reconciled before the next entry.
        pending = tuple(sorted(order.intent_id for k, order in a.pending_exits.items()
                               if self.halt_pending or a.positions[k].product == product))
        reading = discipline.LedgerReading(
            RUN, a.day, at, bar.source_identity, discipline.EQUITY_NET, a.day_start,
            a.valuation()['equity'], sum(p.quantity for p in a.positions.values()),
            pending, resolved)
        event = discipline.DisciplineEvent(RUN, product, at, f'{RUN}:{product}:{at.isoformat()}',
                                           session, reading, self.budget)
        result = discipline.advance(self.controls.get(product, discipline.initial_state(RUN)), event)
        self.controls[product] = result.state
        return result

    def _protect(self, minute, state, series, point):
        key, freq = state.contract, state.period.active_frequency
        pair = list(series.bars)[-2:]
        at = minute.execution.bar.bar_end
        prev, cur = pair
        cross = scans._cross(prev, cur)
        reverse = 'DEATH' if state.exit_state.side == 'LONG' else 'GOLDEN'
        bar = exits.ExitObservation(state.product, key, freq, at, at + TICK, D(cur['close']),
                                    c.end(prev), D(prev['low']), D(prev['high']), D(str(cur['ema'])),
                                    raw_macd_cross=bool(cross and cross[0] == reverse))
        if _jm(state):
            options = dict(previous_close=D(prev['close']), structure_point=point)
            floating = mark = None
            if freq == '30m':
                options['active_bar_started_at'] = max(c.end(prev), minute.execution.bar.session_open_at)
                if key not in self.account.unproven_marks:
                    floating = sum((bar.close - lot.price) * lot.quantity * minute.execution.facts.multiplier
                                   for lot in self.account.positions[key].lots)
                    mark = minute.received_at
            frame = c.DecisionFrame(at + TICK, exit=bar, gross_floating=floating, mark_at=mark)
            result = holding.advance_jm_research(state, frame, **options).decision
            state = result.state
            step = dict(bar_end=at, frequency=freq, close=bar.close, ema21=bar.ema21, previous_low=bar.previous_low,
                        quantity=state.quantity, **c.blind.decision_view(result))
        else:
            if state.exit_state.side == 'SHORT':
                position = replace(self.shorts[key], decision=state)
                result = short.advance_short_holding(position, short.ShortHoldingFrame(
                    bar, self.account.day, True, c.end(prev) + TICK))
                self.shorts[key] = result.position
                state = result.position.decision
            else:
                result = decision.advance(state, c.DecisionFrame(at + TICK, exit=bar))
                state = result.state
            step = dict(bar_end=at, frequency=freq, quantity=state.quantity, status=result.status,
                        reasons=result.reasons, observations=getattr(result, 'observations', ()))
        if result.status == 'EXIT_INTENT':
            self.account.apply(SubmitExit(result.exit))
        self.trace.append(dict(contract=key, **step))
        self.states[key] = state
        return state

    def _period(self, minute, released, signals):
        bar = minute.execution.bar
        product, key, at = bar.product, bar.physical_contract, bar.bar_end
        state = self.states[key]
        active = state.period.active_frequency if state.period else None
        tapes = {f: self.series[product, key, f] for f in scans.FREQUENCIES}
        old = [_fact(state, f, s) for f, s in tapes.items()]
        facts, observed, entries = list(old), {}, []
        for f, raw in released.items():
            s = tapes[f]
            point = s.step(joint.clock._raw(raw))
            facts.append(_fact(state, f, s))
            cross = scans._cross(*list(s.bars)[-2:])
            if cross:
                side = 'LONG' if cross[0] == 'GOLDEN' else 'SHORT'
                observed[f] = (side, cross[1])
                facts.append(_fact(state, f, s, 'MACD_CROSS', side))
            if active == f and at > state.period.active_since:
                managed = self._protect(minute, state, s, point)
                if managed.exit_state.pending:
                    state = replace(state, exit_state=managed.exit_state)
                    facts.append(_fact(state, f, s, 'EXIT_ONLY', managed.exit_state.side,
                                       managed.exit_state.pending.intent_id))
        if observed != {x['frequency']: (x['side'], _chart(x).height_points) for x in signals}:
            raise ValueError('ALLOCATION_CROSS_DRIFT')
        if not signals:
            return None
        for x in signals:
            if _independent(x):
                entries.append(x)
                facts.append(_fact(state, x['frequency'], tapes[x['frequency']], 'INDEPENDENT_ENTRY',
                                   x['side'], x['event_id'] + ':' + c.MODEL_SHA))
        standing, scope = None, 'UNSPECIFIED'
        if _jm(state) or len(entries) == 1 and (product, entries[0]['frequency'], entries[0]['side']) == (
                'jm', '15m', 'LONG'):
            scope = periods.JM_SCOPE
            if entries and entries[0]['learned']['local_shape'] in ('STANDING_ABOVE_RISING', 'JUST_RECLAIMED'):
                finding = ('ESTABLISHED_ABOVE_RISING_EMA'
                           if entries[0]['learned']['local_shape'] == 'STANDING_ABOVE_RISING' else 'JUST_RECLAIMED')
                standing = periods.StandingEvidence(product, key, '15m', at, at, tapes['15m'].source, finding)
        return periods.evaluate_period_sequence(
            state, tuple(facts), as_of=at + TICK, trading_day=bar.trading_day,
            prior_trading_day=DAY(self.proofs[product][bar.trading_day][0]['prior_trading_day']),
            scope=scope, standing=standing,
            prior_endpoints=tuple((at, x.fact.frequency, x.fact.bar_end) for x in old if x.fact.frequency != '1d'))

    def _opportunity(self, signal, result, control, minute, row):
        a, frame = self.account, _chart(signal)
        key, p, f, side = frame.contract, frame.scope.product, frame.scope.frequency, frame.scope.side
        at = frame.bar_end
        if signal['status'] != 'OPEN':
            row['applied'] = signal['status']
        elif not _independent(signal):
            row['applied'] = 'WAIT_SIGNAL_EVIDENCE'
        elif result.entry.status != 'RECHECK_ENTRY':
            row['applied'] = 'WAIT_PERIOD_EVIDENCE'
        elif (control.status not in ('WAIT_RISK_FACTS', 'SESSION_CLOSED_OR_AT_BOUNDARY')
              or a.day_halted or control.daily_loss is None or control.approved_budget is None
              or control.daily_loss >= control.approved_budget or self.halt_pending):
            row['applied'] = 'RESEARCH_HALT'
        else:
            entry = result.entry.entry_for_review
            if entry is None or (entry.contract, entry.frequency, entry.side, entry.bar_end) != (key, f, side, at):
                raise ValueError('ALLOCATION_PERIOD_IDENTITY')
            price = frame.close - (c.blind.RISK_PROBE if side == 'LONG' else -c.blind.RISK_PROBE)
            if price <= 0:
                row['applied'] = 'RESEARCH_PROBE_OUT_OF_DOMAIN'
                return None
            stop = sizing.TechnicalStop(key, f, side, price, at, at, 'RESEARCH_ADMISSION_PROBE_ONLY')
            budget = sizing.RiskBudget(a.policy.trade_risk_limit, a.day, self.start, 'RESEARCH_TRADE_CAP_ONLY')
            plan = sizing.plan_position(contract=key, frequency=f, side=side, trading_day=a.day, decision_at=at + TICK,
                                        entry_reference=frame.close, multiplier=minute.execution.facts.multiplier,
                                        budget=budget, stop=stop)
            row['research_plan'] = asdict(plan)
            identity = f'{RUN}:SIMULATION_ONLY:{signal["event_id"]}'
            request = OpenRequest(identity, p, key, side, c.blind.OPEN_LOTS, at + TICK, price, identity)
            prior = next((x.prior for x in result.comparisons if x.signal == entry and x.frequency == '1d'), None)
            higher = HigherDirection(key, '1d', prior.bar_end, prior.confirmed_at, prior.source_identity,
                                     {'LONG': 'UP', 'SHORT': 'DOWN', None: 'NEUTRAL'}[prior.side]) if prior else None
            return admission.AdmissionOpportunity(request, frame, plan, higher)
        return None

    def step(self, batch, events, released, *, reviewed_order=None):
        if events:
            first = batch.rows[0].execution.bar
            expected = {m.execution.bar.product: (str(m.execution.bar.trading_day), m.execution.bar.physical_contract)
                        for m in batch.rows}
            events = baseline._batch_signals(dict(at=first.bar_end.isoformat(), trading_day=str(first.trading_day),
                                                  events=events), expected, first.bar_end)
        self._fills(batch)
        a, at = self.account, self.account.last_at
        observations, offers, prepared = defaultdict(list), {}, {}
        for signal in events:
            observations[signal['contract']].append(signal)
        minutes = {m.execution.bar.physical_contract: m for m in batch.rows}
        if not (set(released) | set(observations)) <= minutes.keys():
            raise ValueError('ALLOCATION_NO_SAME_CLOCK_MINUTE')
        # Complete all protection reviews before evaluating *any* new account request.
        reviewed = {k: self._period(minutes[k], released.get(k, {}), observations[k])
                    for k in sorted(set(released) | set(observations))}
        for key in sorted(minutes):
            control = self._control(minutes[key])
            for signal in observations[key]:
                result = reviewed[key]
                row = dict(event_id=signal['event_id'], contract=key, bar_end=at, side=signal['side'],
                           frequency=signal['frequency'], status=signal['status'], reasons=signal['reasons'],
                           period=result.entry.status, period_reasons=result.entry.reasons, conflicts=result.conflicts,
                           active=result.active_frequency, discipline=control.status,
                           background=[(x.frequency, x.relation, x.prior.bar_end if x.prior else None,
                                        bool(x.co_completed)) for x in result.comparisons
                                       if x.signal.frequency == signal['frequency']])
                self.decisions.append(row)
                offer = self._opportunity(signal, result, control, minutes[key], row)
                if offer:
                    identity = offer.request.decision_id
                    offers[identity], prepared[identity] = offer, row
        decisions = admission.submit_admissions(a, tuple(offers.values()), as_of=at + TICK, reviewed_order=reviewed_order)
        if len(decisions) != len(offers) or {item.request.decision_id for item in decisions} != set(offers):
            raise ValueError('ALLOCATION_MISSING_OUTCOME')
        for item in decisions:
            order = item.request
            row = prepared[order.decision_id]
            row.update(admission=asdict(item), applied=item.reason)
            if item.status == 'ADMITTED':
                if a.pending_opens.get(order.contract) != order:
                    raise ValueError('ALLOCATION_OPEN_RECEIPT_MISMATCH')
                intent = c.EntryIntent(order.decision_id, order.product, order.contract, order.side,
                                       order.confirmed_at, row['frequency'], at, a.day)
                self.states[order.contract] = replace(self.states[order.contract], as_of=order.confirmed_at,
                                                      pending_entry=intent)
        self.count += 1
        self.digest = payload_hash((self.digest, at, a.day, a.valuation(), tuple(a.pending_opens),
                                    tuple(sorted(a.pending_exits)), len(a.fills), len(a.order_events),
                                    self.decisions[-len(events):] if events else []))

    def fingerprint(self):
        def ordered(value):
            if isinstance(value, frozenset):
                return sorted(value)
            raise TypeError('ALLOCATION_UNKNOWN_STATE_TYPE')

        cursors = json.dumps(_wire({k: asdict(v) for k, v in self.states.items()}),
                             sort_keys=True, default=ordered, allow_nan=False)
        return payload_hash((self.count, self.digest, self.decisions, self.trace, journal.projection(self.account),
                             self.halt_pending, cursors,
                             {k: asdict(v) for k, v in self.controls.items()},
                             {k: (v.opened_at, v.opening_trading_day, v.last_trading_day,
                                  asdict(v.day_high) if v.day_high else None) for k, v in self.shorts.items()},
                             {k: (s.source, asdict(s.indicator), asdict(s.structure) if s.structure else None)
                              for k, s in self.series.items()}, self.highs))


def run(data, *, until=None, reverse=False):
    joint.clock.inputs.old.read(ROOT / 'docs/research/subing-original-allocation-protocol.md', PROTOCOL)
    signals = scans.replay(data, until=until)
    if until is None and (payload_hash(data) != baseline.SEALED_MARKET
                          or payload_hash(signals) != baseline.CLASSIFICATIONS):
        raise ValueError('ALLOCATION_SEALED_SOURCE')
    forecasts = {DT(group['at']): group for group in signals['batches']}
    proofs, clocks, grouped, coverage, series = scans._market(data, until)
    portfolio = Portfolio(proofs, series)
    times = [(at, exp) for at, exp in baseline._calendar(data['days']) if until is None or at <= until]
    if (tuple(at for at, _ in times) != clocks or until is not None and clocks[-1] != until
            or len(forecasts) != len(signals['batches']) or len(series) != 60):
        raise ValueError('ALLOCATION_SCOPE')
    for (at, expected), record in zip(times, data['minutes'], strict=True):
        batch = baseline._market(record, at, expected)
        signals_at = baseline._batch_signals(forecasts.pop(at, None), expected, at)
        frames = defaultdict(dict)
        for product, freq, raw in grouped.pop(at, ()):
            if expected.get(product) != (raw['trading_day'], raw['contract']) or freq in frames[raw['contract']]:
                raise ValueError('ALLOCATION_RELEASE_SCOPE')
            frames[raw['contract']][freq] = raw
        if reverse:
            batch = c.MinuteBatch(tuple(reversed(batch.rows)))
            signals_at = tuple(reversed(signals_at))
        # Sort only to canonicalize the audit rows. Offers require their own evidence of priority.
        portfolio.step(batch, signals_at, frames)
        if portfolio.count in (15, 16, 45, 46, 556, 1110) or portfolio.account.pending_exits:
            portfolio.checks[portfolio.count] = (at, portfolio.fingerprint())
    if grouped or forecasts or len(portfolio.decisions) != signals['summary']['crosses']:
        raise ValueError('ALLOCATION_UNCONSUMED_MARKET')
    return portfolio


def _identity(account):
    hashes = journal._code_hashes()
    hashes['ranked'] = sha256(Path(ranked.__file__).read_bytes()).hexdigest()
    return dict(run_id=account.run_id, version=ranked.VERSION, policy=_wire(asdict(account.policy)), sources=hashes)


def restore(descriptor, folder):
    identity = descriptor['identity']
    body = identity['policy']
    policy = ResearchPolicy(**{k: tuple(v) if k == 'products' else int(v) if k == 'slippage_ticks' else D(v)
                               for k, v in body.items()})
    account = ranked.RankedAccount(identity['run_id'], policy)
    if identity != _identity(account):
        raise ValueError('ALLOCATION_EXECUTION_VERSION_DRIFT')
    previous, start = journal.digest(identity), 1
    for part in descriptor['parts']:
        journal._restore_part(account, folder, part, start, previous)
        start += part['count']
        previous = part['tail']
        if (payload_hash(journal.projection(account)) != part['projection']
                or list(account.pending_opens) != part['queue']):
            raise ValueError('ALLOCATION_RESTART_DRIFT')
    if start == 1 or start - 1 != descriptor['commands'] or previous != descriptor['tail']:
        raise ValueError('ALLOCATION_INCOMPLETE_CHAIN')
    return account


def _save(account, folder):
    """Capture real pending opens, pending exits and the midpoint using the ranked version."""
    identity = _identity(account)
    shadow = ranked.RankedAccount(account.run_id, account.policy)
    previous = journal.digest(identity)
    tape = account.tape
    first, parts = 0, []
    for count, command in enumerate(tape, 1):
        shadow.apply(command)
        if not isinstance(command, (SubmitOpenings, SubmitExit)) and count not in (len(tape)//2, len(tape)):
            continue
        part = journal._chain(folder / f'{count}.jsonl.gz', tape[first:count], account.run_id, first+1, previous)
        parts.append(dict(**part, projection=payload_hash(journal.projection(shadow)),
                          queue=list(shadow.pending_opens)))
        previous, first = part['tail'], count
    descriptor = dict(identity=identity, parts=parts, commands=len(tape), tail=previous)
    if journal.projection(restore(descriptor, folder)) != journal.projection(account):
        raise ValueError('ALLOCATION_JOURNAL_MISMATCH')
    return descriptor


def _compare(p):
    ref = json.loads(joint.clock.inputs.old.read(baseline.OUTPUT / 'report.json', PREVIOUS))
    old = ref['account']
    new = journal.projection(p.account)
    def fields(items, keys):
        return [{key: item[key] for key in keys} for item in items]

    receipts = ('contract', 'action', 'side', 'quantity', 'price', 'fee_kind', 'fee', 'gross', 'bar_end',
                'fill_at', 'trading_day', 'bar_source', 'execution_source', 'fee_source')
    actions = ('bar_end', 'frequency', 'status', 'reasons', 'quantity', 'close', 'previous_low', 'ema21')
    decisions = ('event_id', 'status', 'reasons')
    old_events = [event for group in ref['clocks'] for event in group['reviews']]
    if (fields(old['fills'], receipts) != fields(new['fills'], receipts)
            or fields(old['order_events'], ('contract', 'at', 'status', 'reason'))
            != fields(new['order_events'], ('contract', 'at', 'status', 'reason'))
            or fields(ref['position_steps'], actions) != fields(_wire(p.trace), actions)
            or fields(old_events, decisions) != fields(_wire(p.decisions), decisions)
            or any(old[k] != new[k] for k in ('cash', 'fees', 'valuation', 'positions', 'valuation_days',
                                               'pending_opens', 'pending_exits'))):
        raise ValueError('ALLOCATION_BASELINE_DIVERGENCE')
    return dict(archive=PREVIOUS, fills=len(new['fills']), management=len(p.trace), classified=len(p.decisions))


def replay(*, publish=False):
    data = inputs.load(expected_sha256=inputs.MARKET_SHA)
    p = run(data)
    comparison = _compare(p)
    if run(data, reverse=True).fingerprint() != p.fingerprint():
        raise ValueError('ALLOCATION_CLOCK_ORDER_DEPENDENCE')
    for count, (at, fingerprint) in p.checks.items():
        if count >= p.count:
            continue
        part = scans.prefix(data, at)
        worker = subprocess.run([sys.executable, '-B', '-m', MODULE, '--prefix'], cwd=ROOT,
                                input=json.dumps(part, allow_nan=False).encode(), stdout=subprocess.PIPE, check=True)
        if json.loads(worker.stdout) != [count, fingerprint]:
            raise ValueError(f'ALLOCATION_PHYSICAL_PREFIX_DRIFT {count}')
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        ledger = _save(p.account, folder)
        if publish:
            target = OUTPUT / 'ledger'
            target.mkdir(parents=True, exist_ok=True)
            for part in ledger['parts']:
                path = target / part['filename']
                if not path.exists():
                    c.blind.publish(path, (folder / part['filename']).read_bytes())
            restore(ledger, target)
    result = _wire(dict(
        run=RUN, protocol=PROTOCOL, market=inputs.MARKET_SHA, model=c.MODEL_SHA, signals=baseline.CLASSIFICATIONS,
        comparison=comparison, positions=holding.POLICY, admission=admission.POLICY, execution=ranked.VERSION,
        scope='OPENED_RESEARCH_ONLY', independent_score=None, owner_risk_missing=joint.UNKNOWN,
        research_lots=c.blind.OPEN_LOTS, admission_probe_points=c.blind.RISK_PROBE,
        counts=Counter(r['applied'] for r in p.decisions),
        products=Counter(r['contract'] for r in p.decisions), clocks=p.count, series=len(p.series),
        fingerprint=p.fingerprint(), reverse_matched=True, verified=p.checks,
        decisions=p.decisions, management=p.trace, account=journal.projection(p.account), journal=ledger))
    if publish:
        raw = c.blind.encoded(result)
        path = OUTPUT / 'report.json'
        if not path.exists():
            c.blind.publish(path, raw)
        if path.read_bytes() != raw:
            raise ValueError('ALLOCATION_CHANGED_REPORT')
    return result


if __name__ == '__main__':
    if sys.argv[1:] == ['--prefix']:
        data = json.load(sys.stdin)
        until = DT(data['minutes'][-1]['value']['rows'][0]['received_at'])
        portfolio = run(data, until=until)
        print(json.dumps([portfolio.count, portfolio.fingerprint()]))
    elif not sys.argv[1:]:
        result = replay(publish=True)
        print(sha256(c.blind.encoded(result)).hexdigest(), result['comparison'], result['counts'])
    else:
        raise SystemExit('unexpected allocation replay option')
