"""Independently reconcile P7 loss streaks and recovery on completed frozen JM research tapes."""
from bisect import bisect_right
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from decimal import Decimal as D
from hashlib import sha256
from itertools import groupby
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_continuous56 as continuous
from scripts.research import subing_adaptive_holding53 as holding
from scripts.research import subing_adaptive_short54 as short


w, base = continuous.w, continuous.base
ROOT = w.f.ROOT
AT = short.AT
TICK = base.p9.TICK
ZERO, CAPITAL = D(0), D(1_000_000)
PLAN = 'f84642e07275fa09bd5b889dc100a755437b5a7aa6a2b674c14df803397c848b'
SOURCE = '212cd7ca537afd5a74a10f9118878b61334d280c8b5c68b20270438988d44fb4'
LAST = date(2026, 3, 31)
ROLLING_RECOVERY = 'research_jm73_rolling_last_two_settled_losses_v1'


def check(ok, reason):
    if not ok:
        raise ValueError('STREAK57_' + reason)


def protocol():
    path = ROOT/'docs/research/subing-adaptive-streak57.md'
    fixed, marker, _ = path.read_bytes().partition('\n## 结果\n'.encode())
    check(marker and sha256(fixed).hexdigest() == PLAN, 'PROTOCOL')
    index = holding.read(continuous.OUTPUT, SOURCE)
    check((index['protocol'], index['version'], index['terms'], index['folds']) ==
          (continuous.PLAN, continuous.VERSION, list(w.TERMS.values()), list(w.FOLDS.values())) and
          tuple(w.TERMS) == tuple(w.FOLDS) == tuple(range(2, 10)), 'INPUT_SCOPE')
    identities = {(r['arm'], r['mode'], r['cost']) for r in index['groups']}
    check(identities == set(continuous.scope()) and len(identities) == len(index['groups']), 'ACCOUNT_MATRIX')
    return index['groups']


class Market:
    def __init__(self, ex):
        self.ex = ex
        self.steps = []
        self.lines, self.active = {}, {}
        self.rolls = []
        self.sessions = {(d.contract, d.sessions[0].trading_day): d.sessions for d in ex.calendar}
        i = 0
        owner = None
        for at, group in groupby(ex.minutes, key=lambda m: m.execution.bar.bar_end):
            rows = tuple(group)
            i += len(rows)
            active, = (m for m in rows if m.active_rank1)
            bar = active.execution.bar
            check(bar.trading_day <= LAST and ex.rank1_by_day[bar.trading_day] == bar.physical_contract and
                  all(m.received_at == at and m.execution.bar.trading_day == bar.trading_day for m in rows), 'MARKET_CLOCK')
            if owner is not None and owner != bar.physical_contract:
                self.rolls.append((at, owner, bar.physical_contract))
            owner = bar.physical_contract
            self.active[at] = active, i
            for minute in rows:
                key = minute.execution.bar.physical_contract, at
                check(key not in self.lines, 'DUPLICATE_MARK')
                self.lines[key] = minute
            self.steps.append((at, bar, rows))
        self.days = sorted(ex.rank1_by_day)
        check(len(self.lines) == len(ex.minutes) and self.days and self.days[-1] <= LAST, 'MARKET_COVERAGE')


def _round_facts(ledger, run, market):
    factor, ticks = base.costs.PROFILES[run['costs']]
    projected = {row['round_id']: row for row in run['projections']['closed_rounds']}
    closed, fills_by_at = [], defaultdict(list)
    seen = set()
    for path in ledger.rounds.values():
        legs = [path.opening, *path.exits]
        values = []
        for leg in legs:
            at = AT(leg['fill_at'])
            check(leg['fill_id'] not in seen and at == AT(leg['bar_end']), 'FILL_ID')
            seen.add(leg['fill_id'])
            execution = market.lines[leg['contract'], at].execution
            bar, terms = execution.bar, execution.facts
            order, = (ev for ev in ledger.orders[leg['decision_id']] if ev['status'] == 'PENDING')
            active = market.lines[leg['contract'], at]
            sign = 1 if leg['side'] == 'LONG' else -1
            opening = leg['action'] == 'OPEN'
            quote = bar.close + sign*(1 if opening else -1)*terms.tick_size*ticks
            fee_kind = 'open' if opening else 'close_today' if leg['trading_day'] == path.opening['trading_day'] else 'close'
            fee_source = terms.fees.source_id if factor == 1 else f'{terms.fees.source_id}:research-cost46-fee-{factor}'
            fee = getattr(terms.fees, fee_kind+'_rate')*factor*quote*terms.multiplier*leg['quantity']
            gross = ZERO if opening else (quote-D(path.opening['price']))*sign*leg['quantity']*terms.multiplier
            check(at > max(AT(order['at']), active.facts_known_at) and str(bar.trading_day) == leg['trading_day']
                  and (D(leg['price']), D(leg['fee']), D(leg['gross']), leg['fee_kind']) == (quote, fee, gross, fee_kind)
                  and (leg['bar_source'], leg['execution_source'], leg['fee_source']) ==
                      (bar.source_identity, terms.source_id, fee_source)
                  and terms.limit_down <= bar.low <= quote <= bar.high <= terms.limit_up
                  and (bar.low < terms.limit_up if (sign == 1) == opening else bar.high > terms.limit_down)
                  and active.minimum_order <= leg['quantity'] <= min(bar.volume, active.maximum_order)
                  and (not opening or active.active_rank1 and leg['quantity'] == active.minimum_order*4), 'FILL_PHYSICAL_COST')
            values.append((gross, fee))
            fills_by_at[at].append(leg)
        if path.closed is not None:
            record = projected.pop(path.position)
            gross, fees = (sum((v[i] for v in values), ZERO) for i in (0, 1))
            end = legs[-1]
            net = gross-fees
            check(net == D(path.closed['net']) and (record['contract'],record['closed_at'],record['trading_day'],
                  record['quantity'], record['fill_ids'], D(record['gross']), D(record['fees'])) == (
                  path.contract, end['fill_at'], end['trading_day'], legs[0]['quantity'],
                  [leg['fill_id'] for leg in legs], gross, fees), 'ROUND_PROJECTION')
            closed.append(dict(at=AT(end['fill_at']), day=date.fromisoformat(end['trading_day']),
                               contract=path.contract, signal=path.signal_at, side=path.side,
                               opened=path.entered, net=net, gross=gross, fees=fees, position=path.position))
    check(not projected and len(seen) == len(run['fills']), 'FILL_AND_ROUND_COVERAGE')
    check(sorted(run['projections']['round_ids']) == sorted(row['position'] for row in closed)
          and sorted(run['projections']['fill_ids']) == sorted(leg['fill_id'] for path in ledger.rounds.values()
                                                               if path.closed is not None for leg in [path.opening, *path.exits]),
          'RISK_PROJECTION_IDS')
    return sorted(closed, key=lambda row: row['at']), fills_by_at


def funding(account, market, fills, focus):
    """Track gross floating loss before and after each settled receipt."""
    by_day = {row['day']: row for row in account['daily']}
    check(list(by_day) == list(map(str, market.days)), 'DAILY_CALENDAR')
    peak_losses, triggers, marks, snapshots = {}, [], {}, {}
    cash = equity = CAPITAL
    held, lots, day, day_start = None, 0, None, CAPITAL
    band_triggered = False
    turn = 0

    def floating():
        if not lots:
            return ZERO
        mark = marks[held['contract']]
        sign = 1 if held['side'] == 'LONG' else -1
        return sign*(mark.bar.close-D(held['price']))*lots*mark.facts.multiplier

    def measure(at):
        nonlocal band_triggered
        loss = max(ZERO, -floating())
        peak_losses[day] = max(peak_losses.get(day, ZERO), loss)
        if not band_triggered and loss >= day_start/20:
            band_triggered = True
            triggers.append((day, at, day_start, loss))

    for at, bar, rows in market.steps:
        if bar.trading_day != day:
            day, day_start, band_triggered = bar.trading_day, equity, False
            known_at = at
        active_contracts = {row.execution.bar.physical_contract for row in rows}
        check(not lots or held['contract'] in active_contracts, 'HELD_MARK_REQUIRED')
        for row in rows:
            marks[row.execution.bar.physical_contract] = row.execution
        measure(at)
        # An outgoing fill is processed before a same-clock opening.
        for leg in sorted(fills.get(at, ()), key=lambda leg: leg['action'] == 'OPEN'):
            cash += D(leg['gross'])-D(leg['fee'])
            if leg['action'] == 'OPEN':
                check(lots == 0, 'SIMULTANEOUS_INVENTORY')
                held, lots = leg, leg['quantity']
            else:
                check(held is not None and held['contract'] == leg['contract'] and 0 < leg['quantity'] <= lots, 'INVENTORY')
                lots -= leg['quantity']
            measure(at)
        equity = cash+floating()
        if at in focus:
            snapshots[at] = dict(day=day, day_start=day_start, known_at=known_at, guarded=band_triggered,
                                 inventory=held['contract'] if lots else None, lots=lots, equity=equity)
        if at == bar.session_close_at:
            current = by_day[str(day)]
            name = held['contract'] if lots else bar.physical_contract
            ref = market.ex.physical_settlement[name, day]
            settled = cash if not lots else cash + (1 if held['side']=='LONG' else -1)*(
                ref-D(held['price']))*lots*marks[name].facts.multiplier
            check((AT(current['at']), D(current['cash']), D(current['equity']), D(current['close_equity']),
                   D(current['settlement']), current['open_quantity']) == (at, cash, settled, equity, ref, lots), 'VALUATION')
            turn += 1
    projection = account['projections']
    recorded = [(date.fromisoformat(a), AT(b), D(c), D(d)) for a,b,c,d in projection['day_loss_triggers']]
    peaks = {date.fromisoformat(d):D(amount) for d,amount in projection['daily_floating_losses'].items()}
    check(turn == len(by_day) and triggers == recorded, 'DAILY_P7_TRIGGERS')
    check(peak_losses == peaks and max(peak_losses.values(), default=ZERO) == D(projection['largest_floating_loss']),
          'DAILY_FLOATING_PEAKS')
    check((day, known_at, day_start, lots) == (date.fromisoformat(projection['day']),
          AT(projection['day_start_known_at']), D(projection['day_start']), account['ending_lots']), 'DAILY_P7_TERMINAL')
    return snapshots, triggers, max(peak_losses.values(), default=ZERO)


@dataclass(frozen=True)
class Streak:
    losses: tuple = ()
    halted: date | None = None
    touched: bool = False

    def close(self, row):
        if self.halted is not None:
            return self
        losses = (*self.losses, row) if row['net'] < 0 else ()
        return Streak(losses, row['day'] if len(losses) == 3 else None, True)

    def qualifies_day(self, day):
        return self.halted is not None and self.halted < day

    def recovered(self, report):
        """Validate the explicit research alternative without changing legacy reset semantics."""
        check(self.halted is not None and len(self.losses)==3,'NOT_SUSPENDED')
        model = report.get('research_recovery')
        check(model is None or model==ROLLING_RECOVERY,'RECOVERY_PROFILE')
        return Streak(self.losses[-2:] if model else (),touched=True)


def commands(account):
    reviews, subjects, bases = {}, {}, {}
    for index, item in enumerate(account['ledger_commands']):
        cmd = item['command']
        kind, value = cmd['kind'], cmd['value']
        if kind == 'ReviewOpportunity':
            ev = value['evidence']
            key = AT(ev['known_at'])
            check(key not in reviews, 'DUPLICATE_REVIEW_COMMAND')
            reviews[key] = (item['after'], index, ev)
        elif kind == 'SubmitOpenings':
            request, = value['requests']
            check(request['decision_id'] not in subjects, 'DUPLICATE_OPEN_COMMAND')
            subjects[request['decision_id']] = (item['after'], index, request)
        elif kind == 'Basis':
            key = AT(value['bar_end'])
            check(key not in bases, 'DUPLICATE_P6_BASIS')
            bases[key] = (item['after'], index, value)
    return reviews, subjects, bases


def working(ledger, at):
    result = []
    for rows in ledger.orders.values():
        statuses = [row for row in rows if AT(row['at']) <= at]
        if any(row['status'] == 'PENDING' for row in statuses) and not any(
                row['status'] in holding.ORDER_TERMINAL for row in statuses):
            result.append(statuses[0]['decision_id'])
    return sorted(result)


def opportunity(recovery, state, market, ledger, snapshots, signals, attempts, cmd, subjects, bases, plans):
    evidence = recovery['evidence']
    at, known = AT(evidence['bar_end']), AT(evidence['known_at'])
    m, minute_offset = market.active[at]
    bar = m.execution.bar
    windows = market.sessions[bar.physical_contract, bar.trading_day]
    session, = (row for row in windows if row.start < at <= row.end)
    review = evidence['completion']
    signal = signals[at]
    attempt = attempts[at]
    prior, order_i, declared = cmd
    check(prior == minute_offset and declared == evidence and evidence['independently_qualified'] is True and
          known == at+TICK and known <= session.end and session.known_at <= at and m.facts_known_at < at and
          m.active_rank1 and (evidence['contract'], evidence['day']) == (bar.physical_contract, str(bar.trading_day)) and
          (review['contract'], review['frequency'], AT(review['expected_end']), AT(review['observed_at']), review['session']) ==
          (bar.physical_contract, '15m', at, known, _wire(asdict(session))) and
          (at-session.start) % timedelta(minutes=15) == timedelta(0), 'RECOVERY_PHYSICAL_CLOCK')
    check(signal['at'] == evidence['bar_end'] and signal['contract'] == bar.physical_contract
          and signal['confirmed_at'] == evidence['known_at'] and signal['action'] == 'OPEN_'+signal['side']
          and signal['range_reason'] == 'P17_RANGE_EXIT_CONFIRMED' and signal['aligned'] is True
          and signal['geometry'] == 'NEAR' and (attempt['contract'], attempt['known_at'], attempt['evidence']) ==
          (signal['contract'], signal['confirmed_at'], signal['evidence']) and
          evidence['source_identity'] == payload_hash((base.entry.POLICY, signal, bar.source_identity)) and
          attempt['planned'] == 4*m.minimum_order and 'sizing' in attempt, 'RECOVERY_ENTRY_BASIS')
    snapshot = snapshots[at]
    pending = working(ledger, at)
    allowed = (state.qualifies_day(bar.trading_day) and not snapshot['lots'] and not pending and not snapshot['guarded']
               and snapshot['known_at'] <= at and snapshot['day_start'] > 0)
    check(allowed == recovery['allowed'], 'INDEPENDENT_RECOVERY_DECISION')
    receipts = []
    if allowed:
        decision = attempt['request_id']
        order_offset, j, request = subjects[decision]
        basis_offset, k, basis = bases[at]
        stored_basis, plan = plans[decision]
        protection = D(basis['ema']) + (15 if signal['side']=='SHORT' else -15)
        check(attempt['status'] == 'QUEUED' and order_offset == basis_offset == prior and order_i < k < j
              and (request['contract'], request['confirmed_at'], request['evidence_id']) ==
              (signal['contract'], signal['confirmed_at'], evidence['source_identity']), 'RECOVERY_SUBMISSION_ORDER')
        check((basis['contract'], basis['frequency'], basis['side'], basis['source_identity']) ==
              (signal['contract'], '15m', signal['side'], evidence['source_identity']) and stored_basis == basis
              and plan['status'] == 'P6_RISK_ESTIMATED' and plan['target_lots'] == request['quantity'] == attempt['planned']
              and D(request['risk_stop']) == protection == D(attempt['stop']) == D(plan['formula_price']), 'RECOVERY_P6_ORDER')
        receipts = ledger.orders[decision]
        check(receipts and receipts[0]['status'] == 'PENDING' and AT(receipts[0]['at']) == known, 'RECOVERY_RECEIPT')
    return dict(known_at=known, contract=bar.physical_contract, day=bar.trading_day, allowed=allowed,
                previous_stop=state.halted, losses=state.losses, pending=pending, source=evidence['source_identity'],
                session_end=session.end, signal=signal, order_events=receipts)


def audit_account(account, market, seams=()):
    ledger = holding.Ledger(account)
    closed, fills = _round_facts(ledger, account, market)
    projection = account['projections']
    cmd_reviews, subjects, bases = commands(account)
    reviews = {AT(row['evidence']['known_at']): row for row in projection['recoveries']}
    check(len(reviews) == len(projection['recoveries']) and reviews.keys() == cmd_reviews.keys(), 'RECOVERY_COMMANDS')
    signals = {AT(row['at']): row for row in account['signal_decisions']}
    attempts = {AT(row['at']): row for row in account['attempts']}
    check(len(signals) == len(account['signal_decisions']) and payload_hash(account['signal_decisions']) == account['signals']
          and len(attempts) == len(account['attempts']) and attempts.keys() <= signals.keys(), 'SIGNAL_IDENTITY')
    focus = set(attempts) | {AT(row['at']) for row in account['switches']} | set(seams)
    snapshots, daily, worst = funding(account, market, fills, focus)
    marks, states, episodes, recovered = [], [], [], []
    state = Streak()
    events = [(row['at'], 'close', row) for row in closed]
    events.extend((at, 'recover', rec) for at, rec in reviews.items())
    for at, group in groupby(sorted(events, key=lambda row: row[0]), key=lambda row: row[0]):
        item, = tuple(group)
        _, action, row = item
        if action == 'close':
            previous = state
            state = state.close(row)
            if previous.halted is None and state.halted is not None:
                episodes.append(dict(halted_at=at, day=row['day'], contract=row['contract'], losses=state.losses))
        else:
            decision = opportunity(row, state, market, ledger, snapshots, signals, attempts, cmd_reviews[at], subjects,
                                   bases, projection['opening_plans'])
            recovered.append(decision)
            if decision['allowed']:
                state = Streak(touched=True)
        marks.append(at)
        states.append(state)
    expected = [['jm', len(state.losses)]] if state.touched else []
    check(expected == projection['counters'] and
          ([['jm', str(state.halted)]] if state.halted is not None else []) == projection['halted_products'],
          'STREAK_FINAL_PROJECTION')

    def as_of(at):
        point = bisect_right(marks, at)-1
        return states[point] if point >= 0 else Streak()

    blocked, decisions = [], {}
    for at, row in attempts.items():
        check(AT(row['known_at']) == at+TICK and at in snapshots, 'ATTEMPT_CLOCK')
        visible = as_of(at+TICK)
        key = row['contract'], row['side'], row['at']
        decisions[key] = dict(status=row['status'], day=snapshots[at]['day'], halted=visible.halted,
                              losses=visible.losses, held=snapshots[at]['inventory'], lots=snapshots[at]['lots'],
                              recovery_same_clock=at+TICK in cmd_reviews)
        if row['status'] == base.p7.STREAK:
            check(visible.halted is not None and row.get('request_id') is None and not snapshots[at]['guarded'], 'BLOCKED_WITHOUT_STREAK')
            blocked.append(dict(at=at, contract=row['contract'], side=row['side'], **decisions[key]))
        elif row['status'] == 'QUEUED':
            check(visible.halted is None and row['request_id'] in subjects, 'QUEUED_WHILE_HALTED')
    seams_audit = [dict(at=at, day=snapshots[at]['day'], lots=snapshots[at]['lots'],
                        halted=as_of(at-TICK).halted, losses=as_of(at-TICK).losses) for at in seams]
    check(market.rolls == [(AT(marker['at']), marker['previous'], marker['current']) for marker in account['switches']],
          'PHYSICAL_SWITCHES')
    rolls = [dict(marker, before_halted=as_of(AT(marker['at'])-TICK).halted,
                  after_halted=as_of(AT(marker['at'])).halted, before_losses=as_of(AT(marker['at'])-TICK).losses,
                  after_losses=as_of(AT(marker['at'])).losses) for marker in account['switches']]
    return dict(ledger=ledger, decisions=decisions, closed=closed, halts=episodes, recoveries=recovered,
                blocked=blocked, seams=seams_audit, rolls=rolls, daily_triggers=daily, worst_floating=worst)


def classify_change(kind, key, old, new, old_path, new_path, old_audit, new_decisions, quarter_end):
    gate = base.p7.STREAK
    if kind == 'ADDED' and old['status'] == gate and new['status'] == 'QUEUED':
        check(old['halted'] is not None, 'OLD_GATE_EVIDENCE')
        return 'DIRECT_P7_ADDED', None
    if kind == 'REMOVED' and new['status'] == gate and old['status'] == 'QUEUED':
        check(new['halted'] is not None, 'CONTINUOUS_GATE_EVIDENCE')
        return 'DIRECT_P7_REMOVED', None
    if kind == 'ADDED' and old['status'] == 'SAME_CLOCK_CHANGE_OR_OCCUPIED' and old['lots']:
        at = AT(key[2])
        paths = [p for p in old_audit['ledger'].rounds.values()
                 if p.entered < at and p.contract == old['held'] and p.quantity(at) == old['lots']]
        if len(paths) == 1:
            competing = paths[0]
            removed = competing.contract, competing.side, competing.signal_at
            if new_decisions[removed]['status'] == gate:
                return 'P7_OCCUPANCY_RELEASE', removed
    if kind == 'CHANGED' and old_path is not None and new_path is not None and old_path.closed is None:
        check(new_path.entered == old_path.entered and old_path.opening['price'] == new_path.opening['price'], 'CARRY_OPEN')
        if any(date.fromisoformat(leg['trading_day']) > quarter_end for leg in new_path.exits):
            return 'CONTINUOUS_EXIT_AFTER_FOLD_END', None
    return 'OTHER_OR_UNATTRIBUTED', None


def compare(group, run, full, quarters):
    old_entries, old_path_owners, old_signals = {}, {}, []
    for r, audit, market in quarters:
        check(old_entries.keys().isdisjoint(audit['decisions']), 'FOLD_ATTEMPT_OVERLAP')
        old_entries.update(audit['decisions'])
        old_signals.extend(r['signal_decisions'])
        for path in audit['ledger'].rounds.values():
            key = path.contract, path.side, path.signal_at
            check(key not in old_path_owners, 'FOLD_POSITION_OVERLAP')
            old_path_owners[key] = path, audit, market.days[-1]
    check(old_signals == run['signal_decisions'] and old_entries.keys() == full['decisions'].keys(), 'FOLD_SIGNAL_PARITY')
    new_entries = full['decisions']
    new_paths = {(p.contract, p.side, p.signal_at):p for p in full['ledger'].rounds.values()}
    result = []
    for key in sorted(old_path_owners.keys() | new_paths.keys()):
        prior, old_audit, quarter_end = old_path_owners.get(key, (None, None, None))
        later = new_paths.get(key)
        before = None if prior is None else short.fill_semantics([prior.opening, *prior.exits], old_audit['ledger'])
        after = None if later is None else short.fill_semantics([later.opening, *later.exits], full['ledger'])
        if before == after:
            continue
        kind = 'ADDED' if prior is None else 'REMOVED' if later is None else 'CHANGED'
        old, new = old_entries[key], new_entries[key]
        if old_audit is None:
            old_audit, = [audit for _, audit, _ in quarters if key in audit['decisions']]
        reason, displaced = classify_change(kind, key, old, new, prior, later, old_audit, new_entries, quarter_end)
        result.append(dict(contract=key[0], side=key[1], signal=key[2], kind=kind, before=before, after=after,
                           cause=reason, displaced_signal=displaced, old_admission=old, continuous_admission=new))
    compare_fields = ('contract', 'side', 'signal', 'kind', 'before', 'after')
    expected = group['quarterly_reference']['changes']
    check(_wire([{key: row[key] for key in compare_fields} for row in result]) == expected, 'FROZEN_PATH_CHANGES')
    transitions = Counter((a['status'],new_entries[key]['status']) for key, a in old_entries.items()
                          if a['status'] != new_entries[key]['status'])
    return result, [dict(before=k[0], after=k[1], count=n) for k, n in sorted(transitions.items())]


def report():
    groups = protocol()
    pieces = [w.execution.read_fold(w.TERMS[n]) for n in continuous.FOLDS]
    fold_markets = [Market(ex) for ex in pieces]
    market = Market(continuous.merge_execution(pieces))
    seam_clocks = [piece.minutes[0].execution.bar.bar_end for piece in pieces[1:]]
    first_active = pieces[0].minutes[0].execution.bar.trading_day
    check((first_active, market.days[-1]) == (date(2024, 4, 1), LAST), 'SCOPE_DATES')
    reports, attribution = [], []
    count = Counter()
    for group in groups:
        arm, mode, cost = group['arm'], group['mode'], group['cost']
        digest = group['account']
        raw = holding.read(continuous.OUTPUT/'accounts', digest)
        check((raw['arm'],raw['mode'],raw['costs'],raw['terms'],raw['minute_count'],raw['protocol']) ==
              (arm,mode,cost,market.ex.sources['snapshot'],len(market.lines),continuous.PLAN), 'CONTINUOUS_ACCOUNT')
        full = audit_account(raw, market, seam_clocks)
        closed, halts, recoveries = full['closed'], full['halts'], full['recoveries']
        check(len(recoveries) == group['recoveries'], 'CONTINUOUS_RECOVERY_SUMMARY')
        count.update(continuous_accounts=1, continuous_closed=len(closed), continuous_halts=len(halts),
                     continuous_recoveries=len(recoveries), continuous_used_gates=len(full['blocked']),
                     daily_triggers=len(full['daily_triggers']))
        q = group['quarterly_reference']
        changes, transitions, fold_summaries = [], [], []
        if q is not None:
            check(arm in w.ARMS and mode in ('control', 'short') and len(q['accounts']) == len(fold_markets), 'PAIRED_SCOPE')
            folder = short.OUTPUT if mode == 'short' else w.OUTPUT
            pieces = []
            for n, shard, archive in zip(continuous.FOLDS, fold_markets, q['accounts'], strict=True):
                piece = holding.read(folder/'accounts', archive)
                check((piece['fold'],piece['arm'],piece['costs'],piece['terms'],piece['minute_count']) ==
                      (n,arm,cost,w.TERMS[n],len(shard.lines)), 'QUARTER_ACCOUNT')
                audit = audit_account(piece, shard)
                fold_summaries.append(dict(fold=n, account=archive, halts=len(audit['halts']), recoveries=len(audit['recoveries']),
                                           episodes=audit['halts'], reviewed=audit['recoveries']))
                count.update(quarter_accounts=1, quarter_closed=len(audit['closed']), quarter_halts=len(audit['halts']),
                             quarter_recoveries=len(audit['recoveries']))
                pieces.append((piece, audit, shard))
            changes, transitions = compare(group, raw, full, pieces)
            attribution.extend(dict(arm=arm, mode=mode, cost=cost, **row) for row in changes)
        reports.append(dict(arm=arm,mode=mode,cost=cost,account=digest,closed=len(closed),
                            halts=halts,recoveries=recoveries,blocked=full['blocked'],seams=full['seams'],rolls=full['rolls'],
                            worst_floating=full['worst_floating'],quarter_facts=fold_summaries,
                            changes=changes,other_admission_transitions=transitions))
    check(count['continuous_accounts'] == 19 and count['quarter_accounts'] == 96, 'ACCOUNT_COVERAGE')
    causes = Counter(r['cause'] for r in attribution)
    unique = {cause:len({(r['contract'],r['side'],r['signal']) for r in attribution if r['cause']==cause}) for cause in causes}
    return _wire(dict(protocol=PLAN,source=SOURCE,coverage=count,attribution=causes,unique_signals_by_cause=unique,
                      accounts=reports))


if __name__ == '__main__':
    print(json.dumps(report(), ensure_ascii=False, sort_keys=True, separators=(',', ':')))
