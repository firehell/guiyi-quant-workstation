"""Physical JM development replay on fixed contract facts. No runtime dependencies or writes."""
from bisect import bisect_left
from itertools import groupby
from dataclasses import asdict, replace
from decimal import Decimal as D
from hashlib import sha256

from app.market_data.research_inputs import payload_hash
from guiyi_quant import subing_original_risk22 as recovery, subing_original_risk23 as p7
from guiyi_quant import subing_original_risk27 as p9
from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, ResearchPolicy, SubmitExit, SubmitOpenings, _direction
from guiyi_quant.subing_original.entry import EntryIntent
from guiyi_quant.subing_original.exits import ExitObligation
from guiyi_quant.subing_original.holding import HandoverApproval
from guiyi_quant.subing_original_feature_review_v2 import ChartScope, CrossChartFacts
from guiyi_quant.subing_original_sizing import TechnicalStop
from scripts.research import subing_adaptive_cost46 as costs, subing_adaptive_portfolio44 as sizing
from scripts.research import subing_adaptive_entry47 as entry, subing_adaptive_management47 as management
from scripts.research import subing_adaptive_roll47 as inputs, subing_original_risk27 as journal


TAPE = 'd1b82ca6ed84d618454d4e9d59fd5eb984f515e80c5d4a9048f65c496663c850'
TERMS = 'f77d3730c8b38ec06d0cf719760f7da254bc938120b91099ea5b01e29c361155'
POLICY = 'subing_adaptive47_jm2405_timed_p7_p9_v1'
PLAN48 = '6e718c57d6b3d91f6a9c6d7db155a55ba787ab2d50a2008e043aa70858be4583'
LANES = ('budget44', 'timed', 'relative04', 'budget48')
OUTPUT = entry.OUTPUT.parent / 'account'
YEAR = 'b4143310470e49d0fbc57254cce9b38d318e9b61210604753f90be7f649f206c'
ARCHIVES = {
    '2024q1': (TERMS, {'JM2405-2024-01-02-2024-03-29': TAPE}),
    '2023': (YEAR, {
        'JM2305-2023-01-03-2023-04-13': 'b5a0e1616db7a0511d29b55a64e66406deaff01501b227cef6fe95c3c2b6395d',
        'JM2309-2023-04-14-2023-08-11': 'f40f9fdae74d14d88bffb4838188736717487bcf4825e917f0a2bb4bb181a59b',
        'JM2401-2023-08-14-2023-12-07': 'bcda4446f2fde9bfda00614fe7864a4e28a60d5eee642c4c891f37ea42da9ee4',
        'JM2405-2023-12-08-2023-12-29': 'da6156752705fed157a7b58df63c29b73109b407a3689e957098d21e317f8a71',
    }),
}


def check(condition, tag):
    if not condition:
        raise ValueError('ACCOUNT47_' + tag)


def frame_for(cross, a, b):
    side, contract = cross['direction'], cross['physical_contract']
    volume, previous = D(b['volume']), D(a['volume'])
    ratio = volume / previous if previous > 0 else None
    relation = 'UNKNOWN' if ratio is None else 'HIGHER' if ratio > 1 else 'LOWER' if ratio < 1 else 'EQUAL'
    height, close = D(cross['height']), D(b['close'])
    return CrossChartFacts(ChartScope('jm', cross['frequency'], side), contract, entry.AT(b['bar_end']), entry.AT(b['confirmed_at']),
                           b['source'], a['source'], height, close, height/close, ratio, relation, close-D(b['ema']))


def current_gross(position, mark, multiplier):
    sign = 1 if position.side == 'LONG' else -1
    return sum(sign * (mark - lot.price) * lot.quantity * multiplier for lot in position.lots)


def frozen_management_close(tape, bar, frequency, position):
    """Use a proven completed physical close for P9 without requiring strategy indicators."""
    if position.protective_stop is None or _direction(position.side) * (bar.close-position.protective_stop)>0:
        return None
    at, key = bar.bar_end, bar.physical_contract
    ends = tape.ends.get(frequency, ())
    index = bisect_left(ends, at)
    check((tape.product,tape.contract)==(bar.product,key)==(position.product,key) and index<len(ends) and ends[index]==at,
          'P9_PHYSICAL_CLOSE')
    row = tape.rows[frequency][index]
    known = entry.AT(row['confirmed_at'])
    check(row['phase']=='OWNED' and row['quality']=='VERIFIED' and row['completed'] is True and
          known==at+p9.TICK and entry.AT(row['bar_end'])==at and row['trading_day']==str(bar.trading_day) and
          row['close'] is not None and D(str(row['close']))==bar.close and
          isinstance(row['source'],str) and row['source'].strip(), 'P9_PHYSICAL_CLOSE')
    return p9.ManagementClose(position.position_id,key,frequency,at,known,bar.close,row['source'])


def costed(minutes, factor):
    """Keep the reference fee schedule isolated per physical contract and date."""
    terms = {}
    for minute in minutes:
        f = minute.execution.facts
        key = f.physical_contract, f.trading_day
        if key not in terms:
            terms[key] = (f, replace(f, fees=costs._scaled_schedule(f.fees, factor)))
        native, scaled = terms[key]
        check(f == native, 'SCHEDULE_DRIFT')
        yield replace(minute, execution=replace(minute.execution, facts=scaled))


class Replay:
    cost_profiles = costs.PROFILES

    def _inputs(self, window):
        return ARCHIVES[window]

    def _physical(self, window, path):
        return management.PhysicalEvidence(entry.universe.OUTPUT / window / 'jm' / path / 'receipt.json')

    def _segment_decisions(self, physical, tape):
        return entry.decisions(physical.item, relative=self.lane == 'relative04')

    def __init__(self, segment, execution, profile, lane, *, require_p9_handover=False):
        window = segment['window']
        self.archives = terms, archives = self._inputs(window)
        check(execution.sources['snapshot'] == terms and lane in LANES, 'SCOPE')
        factor, ticks = self.cost_profiles[profile]
        self.lane, self.profile, self.window = lane, profile, window
        self.minutes = tuple(costed(execution.minutes, factor))
        self.settlements = execution.settlement
        self.segments, self.managers, self.rows, self.crosses = {}, {}, {}, {}
        for path, identity in archives.items():
            physical = self._physical(window, path)
            key = physical.contract
            check(physical.identity == identity and key not in self.segments and
                  sha256(entry.universe._bytes(physical.item)).hexdigest() == identity, 'HELD_TAPE')
            tape = entry.Tape(physical.item)
            self.segments[key] = tape, physical
            for row in self._segment_decisions(physical, tape):
                if row['frequency'] == '15m':
                    check(row['at'] not in self.rows, 'DUPLICATE')
                    self.rows[row['at']] = row
            self.crosses.update({entry.AT(x['bar_end']): x for x in physical.item['crossings']['15m']})
            sessions = tuple(s for day in execution.calendar if day.contract == key for s in day.sessions)
            last_rank_end = max(s.end for s in sessions if execution.rank1_by_day[s.trading_day] == key)
            manager = management.ManagementReplay('jm', key, sessions, require_p9_handover=require_p9_handover)
            self.managers[key] = manager
            for f, ends in manager.endpoints.items():
                actual = tuple(entry.AT(b['bar_end']) for b in tape.rows[f] if b['phase'] == 'OWNED')
                check(tuple(t for t in ends if t <= last_rank_end) == actual, 'SESSION_ENDPOINTS_' + f)
        check(self.rows.keys() == self.crosses.keys() and set(self.segments) == set(execution.rank1_by_day.values()),
              'CROSS_COVERAGE')
        self.signal_hash = payload_hash(list(self.rows.values()))
        self.policy = POLICY
        factory = p9.Account
        if window == '2023':
            self.policy = 'subing_adaptive47_jm2023_timed_roll_p7_p9_v1'
        if lane == 'budget48':
            from scripts.research import subing_adaptive_budget48 as budget
            factory = budget.Account
            self.policy += ':' + budget.VERSION
        if lane == 'relative04':
            self.policy += ':' + entry.universe.learning.POLICIES[lane]
        if require_p9_handover:
            self.policy += ':' + management.P9_GATE_POLICY
        run_id = payload_hash((self.policy, entry.POLICY, manager.policy, p9.VERSION, tuple(archives.values()), terms,
                               self.signal_hash, profile, factor, ticks, lane))
        self.book = factory(run_id, ResearchPolicy(('jm',), slippage_ticks=ticks), calendar=execution.calendar)
        self.daily, self.attempts, self.managed, self.switches = [], [], [], []
        self.peak, self.dd = self.book.policy.initial_cash, D(0)

    def opening_cross(self, at):
        return self.crosses[at]

    def attempt(self, minute, row, changed):
        key = row['contract']
        b, m = self.book, self.managers[key]
        bar = minute.execution.bar
        at, day, stamp, side = bar.bar_end, bar.trading_day, row['confirmed_at'], row['side']
        cross = self.opening_cross(at)
        frequency = cross['frequency']
        a, candle = self.segments[key][0].pair(frequency, at)
        check((cross['physical_contract'],cross['direction'],cross['source'],entry.AT(cross['confirmed_at'])) ==
              (key,side,candle['source'],stamp), 'ENTRY_CROSS')
        check(D(candle['close']) == bar.close and entry.DAY(candle['trading_day']) == day and
              stamp == at+p9.TICK and row['action'] == 'OPEN_'+side, 'SIGNAL_MARK')
        record = dict(contract=key, at=at, known_at=stamp, side=side, evidence=row['evidence'])
        self.attempts.append(record)
        if changed or b.positions or b.pending_opens or b.pending_exits:
            record['status'] = 'SAME_CLOCK_CHANGE_OR_OCCUPIED'
            return
        source = payload_hash((entry.POLICY, row, bar.source_identity))
        basis = p9.Basis(key, side, frequency, at, D(candle['ema']), source)
        plan = b.estimate(basis)
        if plan.status != 'P6_RISK_ESTIMATED':
            record['status'] = plan.status
            return
        stop = TechnicalStop(key, frequency, side, plan.formula_price, at, stamp, source)
        frame = frame_for(cross, a, candle)
        result = sizing.size(b, minute, frame, stop, method=sizing.METHODS[0], eligible=True, entry_evidence=source)
        record.update(sizing=result.reason, cost_per_lot=result.per_lot_risk, planned=plan.target_lots,
                      stop=plan.formula_price, budget=result.budget)
        if self.lane in ('budget44', 'budget48') and result.admission is None:
            record['status'] = result.reason
            return
        halted = dict(b.risk.halted_products).get('jm')
        session = b._active_session(bar)
        if halted is not None and halted < day and stamp <= session.end and b._gate('jm') == p7.STREAK:
            clock = recovery.Completion(key, frequency, at, stamp, session)
            b.apply(p7.ReviewOpportunity(recovery.Opportunity(key, day, at, stamp, source, True, clock)))
        if gate := b._gate('jm'):
            record['status'] = gate
            return
        request = (result.admission.request if self.lane in ('budget44', 'budget48') else
                   OpenRequest(f'{b.run_id}:{source}', 'jm', key, side, plan.target_lots,
                               stamp, plan.formula_price, source, True))
        b.apply(basis)
        b.apply(SubmitOpenings(stamp, (request,)))
        record['request_id'] = request.decision_id
        if b.pending_opens.get(key) != request:
            record['status'] = b.order_events[-1].reason
            return
        record['status'] = 'QUEUED'
        m.queue(EntryIntent(request.decision_id, 'jm', key, side, stamp, frequency, at, day))

    def sync_exit(self, key):
        pending = self.book.pending_exits.get(key)
        if pending and pending != self.managers[key].pending:
            check(pending.action == 'CLEAR', 'EXIT_MISMATCH')
            self.managers[key].protect(pending)

    def manage(self, minute):
        key = minute.execution.bar.physical_contract
        b, m = self.book, self.managers[key]
        tape, physical = self.segments[key]
        bar = minute.execution.bar
        pos = b.positions[key]
        at, freq = bar.bar_end, m.state.period.active_frequency
        check(freq == b.management_period(key).active_frequency, 'MANAGER')
        frozen = frozen_management_close(tape,bar,freq,pos)
        if frozen is None:
            pair = physical.pair(freq, at)
            check(pair is not None, 'MANAGEMENT_PREFIX')
            prev, now = pair
            check(now.close == bar.close and now.trading_day == bar.trading_day, 'MANAGEMENT_MARK')
            command = p9.ManagementClose(pos.position_id,key,freq,at,now.known_at,now.close,now.source)
        else:
            command = frozen
        b.apply(command)
        self.sync_exit(key)
        if m.pending and m.pending.action == 'CLEAR':
            self.managed.append(dict(contract=key, at=at, frequency=freq, reasons=m.pending.reasons, status='ACCOUNT_CLEAR'))
            return
        check(frozen is None, 'P9_FROZEN_CLEAR_RECEIPT')
        target = physical.upper(freq, at, pos.side)
        gross = current_gross(pos, bar.close, minute.execution.facts.multiplier)
        step = m.completed(prev, now, gross_floating=gross, upper=target)
        if step['exit'] and step['exit'] != b.pending_exits.get(key):
            b.apply(SubmitExit(step['exit']))
        if period := step['handover']:
            approval = HandoverApproval(period.handover_evidence_id, pos.position_id, pos.product, key, freq,
                                        period.active_frequency, target.bar_end, now.known_at)
            b.apply(p9.ManagementHandover(approval, target))
            check(b.management_period(key) == period, 'P9_HANDOVER')
        self.managed.append(dict(contract=key, at=at, frequency=freq, reasons=step['reasons'], status=step['status'],
                                 handover=asdict(period) if period else None, quantity=pos.quantity))

    def advance(self, batch):
        b = self.book
        minute, = [r for r in batch if r.active_rank1]
        bar = minute.execution.bar
        at, key = bar.bar_end, bar.physical_contract
        m = self.managers[key]
        old = b.rank1.get('jm')
        n, o = len(b.fills), len(b.order_events)
        b.apply(MinuteBatch(batch))
        for event in b.order_events[o:]:
            owner = self.managers[event.contract]
            if owner.state.pending_entry and owner.state.pending_entry.decision_id == event.decision_id and event.status in (
                    'REJECTED', 'EXPIRED', 'CANCELLED'):
                owner.cancel(event)
        for fill in b.fills[n:]:
            self.managers[fill.contract].receive(fill)
        if old and old != key:
            self.switches.append(dict(at=at, previous=old, current=key,
                                      remaining=b.positions[old].quantity if old in b.positions else 0))
            obligation = b.pending_exits.get(old)
            if old in b.positions and (not obligation or obligation.action != 'CLEAR'):
                pos = b.positions[old]
                check(any(r.execution.bar.physical_contract == old for r in batch), 'OLD_LEG_UNAVAILABLE')
                exit_order = ExitObligation(f'{pos.position_id}:roll:{at.isoformat()}', pos.position_id, old,
                                            'CLEAR', pos.quantity, pos.quantity, at+p9.TICK,
                                            ('RANK1_CHANGED_CLOSE_OLD',), (bar.source_identity,))
                b.apply(SubmitExit(exit_order))
        for held in b.positions:
            self.sync_exit(held)
        if b.expects_management_close(key):
            self.manage(minute)
        if obligation := m.minute_mark(minute):
            b.apply(SubmitExit(obligation))
            self.managed.append(dict(contract=key, at=at, frequency=m.state.period.active_frequency,
                                     status='TIME_CLEAR', reasons=obligation.reasons))
        row = self.rows.get(at)
        if row and row['action'].startswith('OPEN_'):
            check(row['contract'] == key, 'OWNER')
            self.attempt(minute, row, len(b.order_events) != o or n != len(b.fills))
        check(not b.unproven_marks and len(b.positions) <= 1, 'MARK')
        for contract, owner in self.managers.items():
            check((b.positions[contract].quantity if contract in b.positions else 0) == owner.state.quantity and
                  b.pending_exits.get(contract) == owner.pending and
                  (b.pending_opens[contract].decision_id if contract in b.pending_opens else None) ==
                  (owner.state.pending_entry.decision_id if owner.state.pending_entry else None), 'RECONCILIATION')
        equity = b.equity()
        self.peak = max(self.peak, equity)
        self.dd = max(self.dd, self.peak-equity)
        if at == bar.session_close_at:
            check(set(b.positions) <= {key}, 'ROLLOVER_INTERRUPTED')
            settlement = self.settlements[bar.trading_day]
            q = current_gross(b.positions[key], settlement, minute.execution.facts.multiplier) if key in b.positions else D(0)
            self.daily.append(dict(day=bar.trading_day, close_equity=equity, settlement=settlement, cash=b.cash,
                                   equity=b.cash+q, open_quantity=m.state.quantity, at=at))

    def drive(self):
        for _, group in groupby(self.minutes, key=lambda r: r.execution.bar.bar_end):
            self.advance(tuple(group))
        check(tuple(d['day'] for d in self.daily) == tuple(sorted(self.settlements)) and
              len(self.attempts) == sum(r['action'].startswith('OPEN_') for r in self.rows.values()), 'END_COVERAGE')
        return self


def audit(run):
    """Rebuild the P9 book, independently price each leg and mark day ends from inventory."""
    b = run.book
    others = []
    restored = type(b)(b.run_id, b.policy, calendar=b.calendar)
    seen = 0
    for cmd in b.tape:
        if isinstance(cmd, MinuteBatch):
            expected = run.minutes[seen:seen+len(cmd.rows)]
            check(cmd.rows == expected, 'MINUTE_DRIFT')
            restored.apply(MinuteBatch(expected))
            seen += len(expected)
        else:
            raw = journal.record(cmd)
            others.append(dict(after=seen, command=raw))
            restored.apply(journal._command(raw))
    check(seen == len(run.minutes) and journal.projection(restored) == journal.projection(b), 'LEDGER_REPLAY')
    if run.lane == 'budget48':
        check(restored.budget_checks == b.budget_checks, 'BUDGET_REPLAY')
    events = {ev.decision_id: ev.at for ev in b.order_events if ev.status == 'PENDING'}
    check(len(events) == sum(ev.status == 'PENDING' for ev in b.order_events), 'DUPLICATE_INTENT')
    fills = {(f.contract, f.bar_end): f for f in b.fills}
    check(len(fills) == len(b.fills) == len({f.fill_id for f in b.fills}), 'DUPLICATE_LEG')
    balance, quantity, opened, count = b.policy.initial_cash, 0, None, 0
    days = {r['day']: r for r in run.daily}
    completed, current = [], []
    # Process an outgoing fill before marking the rank1 day end at that same instant.
    def ordered():
        for _, group in groupby(run.minutes, key=lambda r: r.execution.bar.bar_end):
            yield from sorted(group, key=lambda r: r.active_rank1)

    for minute in ordered():
        bar, f = minute.execution.bar, minute.execution.facts
        at = bar.bar_end
        key = bar.physical_contract
        check(f.physical_contract == key and f.trading_day == bar.trading_day, 'PHYSICAL_TERM')
        if leg := fills.get((key, at)):
            count += 1
            sign = 1 if leg.side == 'LONG' else -1
            buy = (leg.action == 'OPEN') == (sign == 1)
            ticks = (b.policy.slippage_ticks if leg.action == 'OPEN'
                     else getattr(b.policy, 'exit_ticks', b.policy.slippage_ticks))
            quote = bar.close + (1 if buy else -1) * f.tick_size * ticks
            check(leg.contract == key and leg.bar_source == bar.source_identity and leg.execution_source == f.source_id
                  and leg.fee_source == f.fees.source_id and leg.trading_day == bar.trading_day
                  and leg.fill_at == at > max(events[leg.decision_id], minute.facts_known_at)
                  and quote == leg.price and f.limit_down <= bar.low <= quote <= bar.high <= f.limit_up
                  and (bar.low < f.limit_up if buy else bar.high > f.limit_down)
                  and minute.minimum_order <= leg.quantity <= min(bar.volume, minute.maximum_order), 'FILL_FACT')
            if leg.action == 'OPEN':
                check(minute.active_rank1 and quantity == 0 and not current and leg.quantity == 4*minute.minimum_order, 'OPEN_QUANTITY')
                kind, gross, opened, quantity = 'open', D(0), leg, leg.quantity
            else:
                check(0 < leg.quantity <= quantity and leg.side == opened.side and leg.contract == opened.contract, 'EXIT_QUANTITY')
                kind = 'close_today' if leg.trading_day == opened.trading_day else 'close'
                gross = sign*(quote-opened.price)*leg.quantity*f.multiplier
                quantity -= leg.quantity
            fee = getattr(f.fees, kind + '_rate') * quote * leg.quantity * f.multiplier
            check((kind, gross, fee) == (leg.fee_kind, leg.gross, leg.fee), 'FEE_OR_GROSS')
            balance += gross-fee
            current.append(leg)
            if not quantity:
                completed.append(dict(contract=key, entry=opened.fill_at, side=opened.side, exit=leg.fill_at,
                    net=sum(x.gross-x.fee for x in current), legs=[x.fill_id for x in current]))
                current = []
        if minute.active_rank1 and at == bar.session_close_at:
            check(not quantity or opened.contract == key, 'ROLL_MARK')
            day = days[bar.trading_day]
            floating = (sign*(run.settlements[bar.trading_day]-opened.price)*quantity*f.multiplier if quantity else D(0))
            check(day['cash'] == balance and day['equity'] == balance+floating and day['open_quantity'] == quantity,
                  'SETTLEMENT')
    check(count == len(fills) and balance == b.cash and len(completed) == len(b.closed_rounds)
          and all(tuple(r['legs']) == c.fill_ids and r['net'] == c.gross-c.fees
                  for r, c in zip(completed, b.closed_rounds, strict=True)), 'ROUND_RECONCILIATION')
    report = dict(version=run.policy, run_id=b.run_id, window=run.window, terms=run.archives[0],
                factors=run.archives[1], signals=run.signal_hash, switches=run.switches,
                lane=run.lane, costs=run.profile, minute_count=seen, fees=sum(x.fee for x in b.fills),
                gross=sum(x.gross for x in b.fills), settled_net=run.daily[-1]['equity']-b.policy.initial_cash,
                minute_drawdown=run.dd, closed=completed, pending_orders=len(b.pending_opens)+len(b.pending_exits),
                ending_lots=quantity, attempts=run.attempts, management=run.managed, daily=run.daily,
                projections=journal.projection(b), ledger_commands=others, fills=[asdict(x) for x in b.fills],
                order_events=[asdict(x) for x in b.order_events])
    if run.lane == 'budget48':
        report['budget_checks'] = [asdict(x) for x in b.budget_checks]
    return report


def main(window, lanes=LANES):
    protocol = (entry.universe.ROOT / 'docs/research/subing-adaptive-account47.md').read_bytes()
    check(sha256(protocol.split('\n## 结果\n'.encode(), 1)[0]).hexdigest() == PLAN48, 'PROTOCOL')
    entry.check_plan()
    management.check_plan()
    segment = dict(window=window)
    execution = inputs.read_jm(ARCHIVES[window][0], window=window)
    hashes = {}
    for lane in lanes:
        for profile in costs.PROFILES:
            result = audit(Replay(segment, execution, profile, lane, require_p9_handover=True).drive())
            path = entry.store(OUTPUT, result)
            hashes[lane, profile] = path.stem
            print(window, lane, profile, len(result['closed']), result['settled_net'], result['minute_drawdown'],
                  result['ending_lots'], path.stem, flush=True)
    if tuple(lanes) == LANES:
        index = {lane: {profile: hashes[lane, profile] for profile in costs.PROFILES} for lane in lanes}
        print(entry.store(OUTPUT / 'index', dict(window=window, protocol=PLAN48, results=index)), flush=True)


if __name__ == '__main__':
    for name in ARCHIVES:
        main(name)
