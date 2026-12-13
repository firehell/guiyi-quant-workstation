"""Replay two zero-position accounts on the sealed 15-product, two-day market."""
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding22 as holding
from guiyi_quant import subing_original_period_sequence as periods
from guiyi_quant import subing_original_risk22 as rules
from guiyi_quant import subing_original_risk23 as p7
from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.decision import (
    DecisionFrame, DecisionState, apply_account_protection, apply_entry_cancellation,
)
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_allocation as previous
from scripts.research import subing_original_basis25 as basis25
from scripts.research import subing_original_risk22 as confirmations
from scripts.research import subing_original_risk23 as old_p7
from scripts.research import subing_original_risk24 as ledger
from scripts.research import subing_original_shared_inputs as inputs
from scripts.research import subing_original_shared_replay as shared
from scripts.research import subing_original_shared_signals as scans
from scripts.research import subing_original_signals25 as signals25


DT, DAY = datetime.fromisoformat, date.fromisoformat
TICK = timedelta(microseconds=1)
SCOPE = ('jm', 'JM2605', '15m', 'LONG')
LANES = ('strict', 'conditional')


def _calendar(data):
    return tuple(p7.InstrumentDay(day['contract'], tuple(
        SessionProof(DAY(day['day']), DT(window['start']), DT(window['end']),
                     DT(day['sessions'][0]['start']) - TICK, day['source_sha256'])
        for window in day['sessions'])) for product in sorted(data['days']) for day in data['days'][product])


def _gate(event, lane):
    strict = event['current_strict']['status']
    if lane == 'strict':
        return 'READY' if strict in ('OPEN', 'OPEN_SHORT') else strict
    support = event['condition_support']['status']
    if support == 'BLOCKED':
        return 'A16_OR_J2_BLOCKED'
    frozen = event['frozen']['status']
    if frozen != 'OPEN':
        return 'FROZEN_ENTRY_' + frozen
    if event['frozen_basis'] != 'RECOMPUTED_AND_VERIFIED_AGAINST_SEAL':
        return 'WAIT_RECOMPUTED_FROZEN_CLASSIFIER'
    if support != 'PASS_KNOWN_NECESSARY':
        return 'CURRENT_NECESSARY_EVIDENCE_UNPROVEN'
    return 'READY'


def _next_clock_order(plans):
    """Only compare genuine contemporaneous plans. This archive has no reviewed ranking across products."""
    products = Counter(row['product'] for row, _, _, _ in plans)
    distinct = []
    for row, basis, plan, day in plans:
        if products[row['product']] > 1:
            row['result'] = 'SAME_PRODUCT_OPPORTUNITY_CONFLICT'
        else:
            distinct.append((row, basis, plan, day))
    if len(distinct) > 1:
        for row, _, _, _ in distinct:
            row['result'] = 'PEER_COMPARABILITY_OR_ORDER_UNPROVEN'
        return ()
    return tuple(distinct)


class Replay:
    def __init__(self, lane, market, calendar):
        if lane not in LANES:
            raise ValueError('PORTFOLIO25_LANE')
        self.lane, self.market, self.calendar = lane, market, calendar
        self.book = basis25.Account(f'original-portfolio25-{lane}', previous.POLICY, calendar=calendar, market=market)
        self.initial = dict(self.book.valuation(), positions=len(self.book.positions),
                            pending_opens=len(self.book.pending_opens), pending_exits=len(self.book.pending_exits))
        self.states = {day['contract']: DecisionState(product, day['contract'])
                       for product, days in market['days'].items() for day in days}
        self.candidates, self.management, self.restarts = [], [], []
        self.checkpoints = {}

    def _advance_account(self, batch):
        book = self.book
        old_fills, old_orders = len(book.fills), len(book.order_events)
        book.apply(batch)
        changes = set()
        for event in book.order_events[old_orders:]:
            state = self.states[event.contract]
            if event.status in ('FILLED', 'PARTIAL', 'REJECTED', 'CANCELLED', 'EXPIRED'):
                changes.add(state.product)
            if (state.pending_entry and event.decision_id == state.pending_entry.decision_id
                    and event.status in ('REJECTED', 'CANCELLED', 'EXPIRED')):
                self.states[event.contract] = apply_entry_cancellation(state, event)
        for fill in book.fills[old_fills:]:
            self.states[fill.contract] = holding.apply_jm_research_fill(self.states[fill.contract], fill)
        for key, obligation in book.pending_exits.items():
            state = self.states[key]
            if not state.exit_state or state.exit_state.pending != obligation:
                self.states[key] = apply_account_protection(state, obligation)
        return changes

    def _reconcile(self):
        book = self.book
        for contract, state in self.states.items():
            owned, pending = book.positions.get(contract), book.pending_opens.get(contract)
            if (state.quantity != (owned.quantity if owned else 0)
                    or (state.exit_state.pending if state.exit_state else None) != book.pending_exits.get(contract)
                    or (state.pending_entry.decision_id if state.pending_entry else None)
                    != (pending.decision_id if pending else None)):
                raise ValueError('PORTFOLIO25_STRATEGY_ACCOUNT_RECONCILIATION')

    def _manage(self, minute, tape, point):
        book = self.book
        bar = minute.execution.bar
        state = self.states[bar.physical_contract]
        frequency = state.period.active_frequency
        pair = tuple({**row, 'ema21': row['ema']} for row in tuple(tape.bars)[-2:])
        stamp = minute.received_at + TICK
        reading = shared.c.blind.technical_observation(pair, frequency, stamp)
        if (reading.bar_end != bar.bar_end or reading.close != bar.close
                or reading.confirmed_at != stamp or len(pair) != 2):
            raise ValueError('PORTFOLIO25_MANAGEMENT_MARK')
        options = dict(previous_close=Decimal(pair[0]['close']), structure_point=point)
        gross = mark = None
        if frequency == '30m':
            options['active_bar_started_at'] = max(shared.c.end(pair[0]), bar.session_open_at)
            if bar.physical_contract not in book.unproven_marks:
                gross = sum((reading.close - lot.price) * lot.quantity * minute.execution.facts.multiplier
                            for lot in book.positions[bar.physical_contract].lots)
                mark = minute.received_at
        decision = holding.advance_jm_research(
            state, DecisionFrame(stamp, exit=reading, gross_floating=gross, mark_at=mark), **options).decision
        if decision.status == 'EXIT_INTENT':
            book.apply(SubmitExit(decision.exit))
        self.states[bar.physical_contract] = decision.state
        self.management.append(dict(contract=state.contract, bar_end=reading.bar_end, frequency=frequency,
                                    quantity=decision.state.quantity, **shared.c.blind.decision_view(decision)))

    def _period(self, event, state, market_tapes, priors, peers):
        at, day = DT(event['bar_end']), DAY(event['trading_day'])
        frequency, side = event['frequency'], event['side']
        source = event['ema21']['source_identity']
        identity = event['event_id']
        old = [fact for fact in priors if fact.fact.bar_end < at]
        current = [previous._fact(state, f, tape) for f, tape in market_tapes.items()
                   if shared.c.end(tape.bars[-1]) == at]
        for peer in peers:
            f = peer['frequency']
            current.append(previous._fact(state, f, market_tapes[f], 'MACD_CROSS', peer['side']))
        current.append(previous._fact(state, frequency, market_tapes[frequency], 'INDEPENDENT_ENTRY',
                                      side, identity + ':' + self.lane))
        assessed = event['current_strict'] if self.lane == 'strict' else event['frozen']
        shape = assessed.get('local_shape')
        standing = None
        if shape in ('STANDING_ABOVE_RISING', 'JUST_RECLAIMED'):
            finding = 'ESTABLISHED_ABOVE_RISING_EMA' if shape == 'STANDING_ABOVE_RISING' else shape
            standing = periods.StandingEvidence(state.product, state.contract, frequency, at, at, source, finding)
        proof = next(item for item in self.market['days'][state.product] if DAY(item['day']) == day)
        return periods.evaluate_period_sequence(
            state, tuple(old + current), as_of=at + TICK, trading_day=day,
            prior_trading_day=DAY(proof['prior_trading_day']), scope=periods.JM_SCOPE, standing=standing,
            prior_endpoints=tuple((at, item.fact.frequency, item.fact.bar_end)
                                  for item in old if item.fact.frequency != '1d'))

    def _plan(self, event, minute, changes, market_tapes, priors, peers):
        row = dict(event_id=event['event_id'], at=event['bar_end'], product=event['product'],
                   contract=event['contract'], frequency=event['frequency'], side=event['side'],
                   strict=event['current_strict'], frozen=event['frozen'], actual_volume=event['actual_volume'],
                   frozen_basis=event['frozen_basis'],
                   current_conditions=event['condition_support'], result=_gate(event, self.lane))
        self.candidates.append(row)
        if row['result'] != 'READY':
            return None
        b, book = minute.execution.bar, self.book
        scope = b.product, b.physical_contract, event['frequency'], event['side']
        if scope != SCOPE:
            row['result'] = 'WAIT_OPENING_AND_HOLDING_SCOPE'
            return None
        if (any(position.product == b.product for position in book.positions.values())
                or any(request.product == b.product for request in book.pending_opens.values())
                or b.physical_contract in book.pending_exits):
            row['result'] = 'SAME_PRODUCT_POSITION_OR_PENDING_ORDER'
            return None
        if b.product in changes:
            row['result'] = 'ACCOUNT_EVENT_AT_SIGNAL_CLOCK'
            return None
        state = self.states[b.physical_contract]
        review = self._period(event, state, market_tapes, priors, peers)
        row['period'] = dict(status=review.entry.status, reasons=review.entry.reasons, conflicts=review.conflicts)
        if review.entry.status != 'RECHECK_ENTRY':
            row['result'] = 'WAIT_PERIOD_EVIDENCE'
            return None
        ema = event['ema21']
        basis = ledger.account.Basis(b.physical_contract, event['side'], event['frequency'], b.bar_end,
                                     Decimal(ema['value']), ema['source_identity'])
        row['basis'] = asdict(basis)
        plan = book.estimate(basis)
        row['p6'] = asdict(plan)
        if plan.status != 'P6_RISK_ESTIMATED':
            row['result'] = plan.status
            return None
        return row, basis, plan, b.trading_day

    def _submit(self, row, basis, plan, day):
        book = self.book
        at, key = basis.bar_end, basis.contract
        product = row['product']
        halted = dict(book.risk.halted_products).get(product)
        if halted is not None and halted < day and book._gate(product) == p7.STREAK:
            bar = book.marks[key].execution.bar
            session = book._active_session(bar)
            completion = rules.Completion(key, basis.frequency, at, at, session)
            opportunity = rules.Opportunity(key, day, at, at, basis.source_identity, True, completion)
            book.apply(p7.ReviewOpportunity(opportunity))
            row['recovery_rechecked'] = product not in dict(book.risk.halted_products)
        if reason := book._gate(product):
            row['result'] = reason
            return
        stamp = at + TICK
        identity = f"{book.run_id}:{row['event_id']}"
        request = OpenRequest(identity, product, key, basis.side, plan.target_lots, stamp,
                              plan.formula_price, basis.source_identity, protective_stop=True)
        book.apply(basis)
        book.apply(SubmitOpenings(stamp, (request,)))
        row['request_id'] = identity
        if book.pending_opens.get(key) != request:
            row['result'] = book.order_events[-1].reason
            return
        row['result'] = 'RESEARCH_OPEN_QUEUED'
        self.states[key] = replace(self.states[key], as_of=stamp, pending_entry=EntryIntent(
            identity, product, key, basis.side, stamp, basis.frequency, at, day))

    def step(self, batch, events, released, available, priors):
        changes = self._advance_account(batch)
        minutes = {m.execution.bar.physical_contract: m for m in batch.rows}
        for contract in sorted(released):
            state = self.states[contract]
            if state.quantity and state.period.active_frequency in released[contract]:
                tape, point = released[contract][state.period.active_frequency]
                self._manage(minutes[contract], tape, point)
        peers = defaultdict(list)
        for event in events:
            peers[event['contract']].append(event)
        plans = []
        for event in sorted(events, key=lambda row: row['event_id']):
            key = event['contract']
            plan = self._plan(event, minutes[key], changes, available[key], priors[key], peers[key])
            if plan:
                plans.append(plan)
        for item in _next_clock_order(plans):
            self._submit(*item)
        self._reconcile()
        book = self.book
        for key, active in (('open_pending', book.pending_opens), ('exit_pending', book.pending_exits),
                            ('product_paused', book.risk.halted_products), ('global_liquidation', book.clear_pending)):
            if active:
                self.checkpoints.setdefault(key, book.last_at)

    def restart(self):
        book = self.book
        projection = ledger.projection(book)
        records = (ledger.record(command) for command in book.tape)
        restored = basis25.restore(book.run_id, book.policy, records, calendar=self.calendar, market=self.market)
        if ledger.projection(restored) != projection or restored.minute_count != book.minute_count:
            raise ValueError('PORTFOLIO25_ACCOUNT_RESTART_DRIFT')
        self.book = restored
        self._reconcile()
        self.restarts.append(dict(at=restored.last_at, account_sha256=payload_hash(projection),
                                  holding_sha256=self._holding_digest()))

    def _holding_digest(self):
        def ordered_set(value):
            if isinstance(value, frozenset):
                return sorted(value)
            raise TypeError('PORTFOLIO25_HOLDING_STATE_SERIALIZATION')

        state = _wire({key: asdict(value) for key, value in self.states.items()})
        encoded = json.dumps(state, sort_keys=True, default=ordered_set, separators=(',', ':'), allow_nan=False)
        return sha256(encoded.encode()).hexdigest()

    def report(self):
        book = self.book
        cash_change = sum((fill.gross - fill.fee for fill in book.fills), Decimal(0))
        requested = {row['request_id']: row for row in self.candidates if 'request_id' in row}
        fills = [asdict(fill) for fill in book.fills]
        if (book.cash != book.policy.initial_cash + cash_change
                or {f.decision_id for f in book.fills if f.action == 'OPEN'} - requested.keys()):
            raise ValueError('PORTFOLIO25_CASH_OR_ORDER_IDENTITY')
        tape = tuple(ledger.record(command) for command in book.tape)
        return dict(run_id=book.run_id, initial=self.initial, minutes=book.minute_count,
                    candidates=self.candidates, results=Counter(row['result'] for row in self.candidates),
                    management=self.management, fills=fills, account=ledger.projection(book),
                    holding_sha256=self._holding_digest(),
                    journal_sha256=payload_hash(tape),
                    commands=Counter(command['kind'] for command in tape),
                    checkpoints=self.checkpoints, restarts=self.restarts)


def _release(rows, expected, tapes):
    released, available, priors = defaultdict(dict), {}, {}
    for product, frequency, raw in sorted(rows, key=lambda item: (item[0], item[1])):
        key = raw['contract']
        if expected.get(product) != (raw['trading_day'], key) or frequency in released[key]:
            raise ValueError('PORTFOLIO25_PERIOD_ENDPOINT')
        if key not in available:
            product_tapes = {f: tapes[product, key, f] for f in scans.FREQUENCIES
                             if (product, key, f) in tapes}
            state = DecisionState(product, key)
            priors[key] = tuple(previous._fact(state, f, series) for f, series in product_tapes.items()
                                if series.bars and series.bars[-1]['ema'] is not None)
            available[key] = product_tapes
        series = available[key][frequency]
        point = series.step(scans.clock._raw(raw))
        released[key][frequency] = series, point
    return released, available, priors


def _check_events(events, at, expected, released):
    crossed = {}
    for contract, frames in released.items():
        for frequency, (series, _) in frames.items():
            if len(series.bars) < 2:
                continue
            before, now = tuple(series.bars)[-2:]
            point = scans._cross(before, now)
            if point:
                crossed[contract, frequency] = point, before, now, series.source
    seen = set()
    for event in events:
        product, contract, frequency = (event[key] for key in ('product', 'contract', 'frequency'))
        slot = contract, frequency
        if slot in seen or slot not in crossed:
            raise ValueError('PORTFOLIO25_SIGNAL_ENDPOINT')
        seen.add(slot)
        point, before, now, source = crossed[slot]
        ema = event['ema21']
        event_at = event['bar_end']
        if (expected.get(product) != (event['trading_day'], contract)
                or DT(event_at) != at or DT(event['confirmed_at']) != at
                or event['event_id'] != f'{product}:{contract}:{frequency}:{event_at}'
                or event['side'] != ('LONG' if point[0] == 'GOLDEN' else 'SHORT')
                or Decimal(event['cross']['height_points']) != point[1]
                or any(event[key].get('intent') is not None for key in ('current_strict', 'frozen'))
                or event['frozen'].get('counterfactual') is not False or event['intent'] is not None
                or scans._decimal(event['actual_volume']) != scans._decimal(now['volume'])
                or scans._decimal(event['previous_volume']) != scans._decimal(before['volume'])
                or scans._decimal(event['close']) != scans._decimal(now['close'])
                or (ema['product'], ema['contract'], ema['frequency'], ema['bar_end'], ema['confirmed_at'])
                != (product, contract, frequency, event_at, event['confirmed_at'])
                or ema['source_identity'] != source or ema['prefix_sha256'] != source
                or ema['bar_source_identity'] != event['event_id']
                or scans._decimal(ema['value']) != scans._decimal(now['ema'])):
            raise ValueError('PORTFOLIO25_SIGNAL_PROVENANCE')
    if seen != crossed.keys():
        raise ValueError('PORTFOLIO25_OMITTED_CROSS')


class _ClockReplay:
    """Verify and consume one physical clock from the chosen market view."""

    def __init__(self, data, classifier, *, until, reverse, verify_restart):
        _, clocks, self._rows, _, self.tapes = scans._market(data, until)
        self._times = [(at, expected) for at, expected in shared._calendar(data['days'])
                       if until is None or at <= until]
        if tuple(at for at, _ in self._times) != clocks or len(self._times) != len(data['minutes']):
            raise ValueError('PORTFOLIO25_MARKET_CLOCK')
        self.market = data
        self._classifier = classifier
        self._reverse = reverse
        self._verify_restart = verify_restart
        self._next = 0
        self._failed = False
        self.last_at = None
        self.signal_report = None
        calendar = _calendar(data)
        self.lanes = {lane: Replay(lane, data, calendar) for lane in LANES}

    def advance(self) -> datetime | None:
        """Consume a single shared clock, or return None when no clock remains."""
        if self._failed:
            raise ValueError('PORTFOLIO25_STREAM_FAILED')
        if self._next == len(self._times):
            return None
        at, expected = self._times[self._next]
        minute = shared._market(self.market['minutes'][self._next], at, expected)
        self._failed = True
        rows = tuple(self._rows.pop(at, ()))
        events = tuple(self._classifier.step(at, rows))
        released, available, priors = _release(rows, expected, self.tapes)
        _check_events(events, at, expected, released)
        if self._reverse:
            minute = MinuteBatch(tuple(reversed(minute.rows)))
            events = tuple(reversed(events))
        for lane in self.lanes.values():
            lane.step(minute, events, released, available, priors)
            if self._verify_restart and (at in lane.checkpoints.values() or self._next + 1 == len(self._times)):
                lane.restart()
        self._next += 1
        self.last_at = at
        self._failed = False
        return at

    def finish(self):
        """Return the reconciled accounts after every clock and crossing was consumed."""
        if self._failed or self._next != len(self._times) or self._rows:
            raise ValueError('PORTFOLIO25_UNCONSUMED_DATA')
        if self.signal_report is None:
            report = self._classifier.finish()
            if any(len(lane.candidates) != report['summary']['crosses'] for lane in self.lanes.values()):
                raise ValueError('PORTFOLIO25_UNCONSUMED_DATA')
            self.signal_report = report
        return self.lanes


class ReplayStream(_ClockReplay):
    """Resume in a fresh process by replaying the full source up to the checkpoint.

    An inclusive cutoff creates a prefix-only instance whose clock cannot advance past it.
    """

    def __init__(self, source, *, until=None, reverse=False, verify_restart=False):
        if payload_hash(source) != shared.SEALED_MARKET:
            raise ValueError('PORTFOLIO25_MARKET_IDENTITY')
        scans._check_until(until)
        data = scans.prefix(source, until) if until is not None else source
        super().__init__(data, signals25.SignalStream(source, until=until),
                         until=until, reverse=reverse, verify_restart=verify_restart)


class _PrecomputedSignals:
    """Supply an explicit forecast comparison to the same clock and provenance checks."""

    def __init__(self, forecasts):
        self.report = forecasts
        self._groups = {DT(batch['at']): batch for batch in forecasts['batches']}
        if len(self._groups) != len(forecasts['batches']):
            raise ValueError('PORTFOLIO25_MARKET_CLOCK')

    def step(self, at, rows):
        batch = self._groups.pop(at, None)
        if batch is None:
            return ()
        events = tuple(batch['events'])
        if not events or any(e['trading_day'] != batch['trading_day'] for e in events):
            raise ValueError('PORTFOLIO25_SIGNAL_BATCH')
        return events

    def finish(self):
        if self._groups:
            raise ValueError('PORTFOLIO25_UNCONSUMED_DATA')
        return self.report


def _consume(stream):
    while stream.advance() is not None:
        pass
    return stream.finish()


def _drive(data, forecasts, *, until, reverse, verify_restart):
    return _consume(_ClockReplay(data, _PrecomputedSignals(forecasts),
                                 until=until, reverse=reverse, verify_restart=verify_restart))


def replay(*, until=None, reverse=False, verify_restart=True):
    source = inputs.load(expected_sha256=inputs.MARKET_SHA)
    stream = ReplayStream(source, until=until, reverse=reverse, verify_restart=verify_restart)
    results = _consume(stream)
    data, forecasts = stream.market, stream.signal_report
    old = None
    if until is None:
        archive = previous.joint.clock.inputs.old.read(previous.OUTPUT / 'report.json', old_p7.ALLOCATION_SHA)
        old = dict(archive_sha256=old_p7.ALLOCATION_SHA, fills=len(json.loads(archive)['account']['fills']),
                   scope=shared.DAYS)
    return _wire(dict(
        policy='ORIGINAL_SHARED_PORTFOLIO25_RESEARCH',
        scope=shared.DAYS, products=scans.PRODUCTS, cutoff=until,
        minute_archive_sha256=inputs.MARKET_SHA, market_prefix_sha256=payload_hash(data),
        signal_classifier_sha256=payload_hash(forecasts), signal_summary=forecasts['summary'],
        risk_answers=confirmations._answer_sources(),
        code_sha256={Path(path).name: sha256(Path(path).read_bytes()).hexdigest() for path in (
            __file__, basis25.__file__, signals25.__file__, ledger.account.__file__, holding.__file__)},
        market_clocks=len(data['minutes']),
        physical_minutes=sum(len(batch['value']['rows']) for batch in data['minutes']),
        old_comparison=old,
        strict=results['strict'].report(), conditional=results['conditional'].report(),
        automatic_protection_scope='RESEARCH_COMPLETED_PHYSICAL_1M_CLOSE_TOUCH',
        independent_score=None,
    ))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, indent=2))
