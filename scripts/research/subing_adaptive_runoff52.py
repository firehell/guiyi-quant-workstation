"""Continue the one registered JM2501 research position without placing new entries."""
from copy import deepcopy
from dataclasses import asdict
from datetime import date, timedelta
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from scripts.research import subing_adaptive_training51 as training
from scripts.research import subing_adaptive_walk51 as walk


base, tapes, execution = walk.base, walk.tapes, walk.execution
ROOT = walk.f.ROOT
OUTPUT = ROOT / 'output/subing-adaptive-52/runoff'
PLAN = 'ec8c3a86daf399e4f8baaff988e31079192539a7c7272138b69bdb101683ac0d'
PREFIX = '81f134d40e1724716c47987fbf625dc145d8d8f5213b32010fcadb6258fb45aa'
PREFIX_FOLD = 'ce1f8a9d1cfa0a553fbb1a918066007ceff1f368a71d09f9d54b696aa94edda7'
NEXT_FOLD = '30d506e3eec47b449325e02f3f812c060851b3dc4c5bae992f07244d32e4bf51'
NEXT_TERMS = '4673825eac661946acdcbebecf111d0731c6c48630ca185162f4bc8631d94fdd'
POLICY = 'subing_adaptive_runoff52_jm2501_no_new_entry_v1'
CONTRACT = 'JM2501'
START, END = date(2024, 10, 1), date(2024, 12, 17)
OPEN_DAY = date(2024, 9, 26)


def check(ok, label):
    if not ok:
        raise ValueError('RUNOFF52_' + label)


def protocol():
    raw = (ROOT / 'docs/research/subing-adaptive-runoff52.md').read_bytes()
    plan, marker, _ = raw.partition('\n## 结果\n'.encode())
    check(marker and sha256(plan).hexdigest() == PLAN, 'PROTOCOL')


def receipt_bytes(value):
    return json.dumps(_wire(value), sort_keys=True, separators=(',', ':'), ensure_ascii=False,
                      allow_nan=False).encode()


class Replay(walk.Replay):
    runoff = False

    def attempt(self, minute, row, changed):
        check(not self.runoff, 'NEW_ENTRY_FORBIDDEN')
        super().attempt(minute, row, changed)


def verify_prefix():
    raw = (walk.OUTPUT / 'accounts' / (PREFIX + '.json')).read_bytes()
    check(sha256(raw).hexdigest() == PREFIX and walk.FOLDS[3] == PREFIX_FOLD, 'PREFIX_IDENTITY')
    ex, physical = walk.prepare(3)
    scale = training.verdicts(3)
    run = Replay(3, ex, physical, 'base', 'ref', scale, training.POLICY).drive()
    report = base.audit(run)
    book = run.book
    report.update(protocol=walk.PLAN, fold=3, fold_sha=PREFIX_FOLD, arm='ref', scale=run.scale_hash,
                  withheld=run.withheld, signal_decisions=list(run.rows.values()),
                  positions=[asdict(x) for x in book.positions.values()],
                  pending=[asdict(x) for x in (*book.pending_opens.values(), *book.pending_exits.values())])
    if receipt_bytes(report) != raw:
        frozen = json.loads(raw)
        delta = ','.join(sorted(key for key, value in _wire(report).items() if frozen.get(key) != value))
        raise ValueError('RUNOFF52_PREFIX_PARITY:' + delta)
    position = book.positions.get(CONTRACT)
    check(len(book.positions) == 1 and position is not None and position.quantity == 4 and position.side == 'LONG'
          and len(book.round_legs[CONTRACT]) == 1 and book.round_legs[CONTRACT][0].trading_day == OPEN_DAY
          and not book.pending_opens and not book.pending_exits and book.rank1['jm'] == CONTRACT
          and book.day < START, 'BOUND_POSITION')
    return run, deepcopy(report)


def continuation_days(rank1, last_owned):
    limit = min(last_owned, END)
    days = tuple(sorted(day for day in rank1 if START <= day <= limit))
    check(days and days[-1] == limit and all(rank1[day] == CONTRACT for day in days), 'RANK1_SCOPE')
    return days


def inputs():
    fold = tapes.load_fold(4)
    check(sha256(tapes.universe._bytes(fold)).hexdigest() == NEXT_FOLD
          and fold['status'] == 'HISTORICAL_DATA_VERIFIED', 'NEXT_FOLD_IDENTITY')
    member, = (row for row in fold['members'] if row['physical_contract'] == CONTRACT)
    last_owned = date.fromisoformat(member['source_last_owned'])
    check(member['rank1_retirement_observed'] and member['last_owned'] == str(last_owned)
          and set(member['complete_frequencies']) == set(tapes.FREQUENCIES), 'NEXT_RANK1_IDENTITY')
    ex = execution.read_fold(NEXT_TERMS)
    check(ex.sources['snapshot'] == NEXT_TERMS and ex.sources['fold'] == 4
          and tuple(map(str, sorted(ex.rank1_by_day))) == tuple(fold['test_days']), 'NEXT_TERMS_IDENTITY')
    days = continuation_days(ex.rank1_by_day, last_owned)
    eligible = frozenset(days)
    calendar = tuple(item for item in ex.calendar if item.contract == CONTRACT and item.sessions[0].trading_day in eligible)
    check(tuple(item.sessions[0].trading_day for item in calendar) == days, 'NEXT_CALENDAR')
    minutes = tuple(m for m in ex.minutes if m.active_rank1 and m.execution.bar.physical_contract == CONTRACT
                    and m.execution.bar.trading_day in eligible)
    expected = tuple((session.trading_day, session.start + timedelta(minutes=i))
                     for item in calendar for session in item.sessions
                     for i in range(1, (session.end-session.start)//timedelta(minutes=1)+1))
    check(tuple((m.execution.bar.trading_day, m.execution.bar.bar_end) for m in minutes) == expected, 'MINUTE_COVERAGE')
    settlements = {day: ex.physical_settlement[CONTRACT, day] for day in days}
    check(settlements == {day: ex.settlement[day] for day in days}, 'PHYSICAL_SETTLEMENT')

    path = (tapes.OUTPUT / member['receipt']).resolve()
    check(path.is_relative_to((tapes.OUTPUT / 'segments').resolve()) and path.name == 'receipt.json', 'SEGMENT_PATH')
    segment = tapes.load_segment(path)
    check(sha256(tapes.universe._bytes(segment)).hexdigest() == member['sha256'] and
          segment['physical_contract'] == CONTRACT and segment['owned_through'] == str(last_owned), 'SEGMENT_IDENTITY')
    end = str(days[-1])
    frequencies = {freq: dict(stream, bars=[row for row in stream['bars'] if row['trading_day'] <= end])
                   for freq, stream in segment['frequencies'].items()}
    # Only management uses this tape. No crossover instructions are imported.
    physical = walk.Physical(dict(segment, test_since=fold['test_since'], test_through=end,
                                  owned_through=end, frequencies=frequencies,
                                  crossings={freq: [] for freq in frequencies}))
    turnover_gaps = [at for key, day, at in ex.turnover_gaps if key == CONTRACT and day in eligible]
    return physical, calendar, minutes, settlements, member['sha256'], turnover_gaps


def bind(run, physical, calendar, settlements):
    book = run.book
    before = base.journal.projection(book)
    restored = type(book)(book.run_id, book.policy, calendar=book.calendar+calendar)
    for command in book.tape:
        restored.apply(command)
    after = base.journal.projection(restored)
    check(before == dict(after, calendar_sha256=before['calendar_sha256']), 'CHECKPOINT_REPLAY')

    previous = run.segments[CONTRACT][1]
    manager = run.managers[CONTRACT]
    sessions = manager.sessions + tuple(session for item in calendar for session in item.sessions)
    clocks = base.management.ManagementReplay('jm', CONTRACT, sessions, require_p9_handover=True)
    final_day = max(settlements)
    for frequency, old_rows in previous.data.items():
        new_rows = physical.data[frequency]
        new_by_end = {row['bar_end']: row for row in new_rows}
        for row in old_rows:
            new = new_by_end.get(row['bar_end'])
            check(new is not None and all(new.get(key) == value for key, value in row.items()
                                         if key not in ('phase', 'fold_phase')), 'FACTOR_PREFIX_PARITY')
        new_owned = tuple(base.entry.AT(row['bar_end']) for row in new_rows if row['phase'] == 'OWNED')
        check(new_owned == clocks.endpoints[frequency][len(manager.endpoints[frequency]):]
              and all(row['trading_day'] <= str(final_day) for row in new_rows), 'FACTOR_ENDPOINTS_' + frequency)
    manager.sessions, manager.days, manager.endpoints = clocks.sessions, clocks.days, clocks.endpoints
    run.segments[CONTRACT] = (run.segments[CONTRACT][0], physical)
    run.book = restored
    run.settlements = run.settlements | settlements
    run.runoff = True


def feed(run, minutes):
    consumed = []
    for minute in minutes:
        book = run.book
        check(set(book.positions) == {CONTRACT} and not book.pending_opens, 'SOLE_RUNOFF_POSITION')
        bar = minute.execution.bar
        check(minute.active_rank1 and bar.physical_contract == CONTRACT and START <= bar.trading_day <= END
              and book.last_at < bar.bar_end, 'RUNOFF_CLOCK')
        previous_count = len(book.fills)
        run.advance((minute,))
        consumed.append(minute)
        fills = book.fills[previous_count:]
        check(all(fill.action in ('REDUCE', 'CLEAR') and fill.contract == CONTRACT for fill in fills), 'UNEXPECTED_FILL')
        if not book.positions:
            check(fills and not book.pending_exits and not book.pending_opens, 'CLOSE_RECEIPT')
            break
    check(consumed, 'EMPTY_EXTENSION')
    return tuple(consumed)


def report():
    protocol()
    run, frozen = verify_prefix()
    physical, calendar, minutes, settlements, segment_sha, turnover_gaps = inputs()
    bind(run, physical, calendar, settlements)
    factor, ticks = base.costs.PROFILES[run.profile]
    check((factor, ticks) == (D(1), 1), 'COST_PROFILE')
    start = len(run.minutes)
    consumed = feed(run, base.costed(minutes, factor))
    run.minutes += consumed
    final = base.audit(run)
    book = run.book
    old_day = frozen['daily'][-1]
    bar = consumed[-1].execution.bar
    end_position = book.positions.get(CONTRACT)
    lot_count = end_position.quantity if end_position else 0
    check(lot_count == final['ending_lots'] and (not lot_count or bar.bar_end == bar.session_close_at),
          'TERMINAL_MARK')
    check(final['attempts'] == frozen['attempts'] and final['switches'] == frozen['switches'], 'ENTRY_OR_ROLL')
    suffix = {}
    for key in ('fills', 'order_events', 'daily', 'management', 'ledger_commands', 'closed'):
        n = len(frozen[key])
        check(final[key][:n] == frozen[key], 'PREFIX_CHANGED_' + key)
        suffix[key] = final[key][n:]

    entry = frozen['fills'][-1]
    fills = suffix['fills']
    gross = sum((D(leg['gross']) for leg in fills), D(0))
    fees = sum((D(leg['fee']) for leg in fills), D(0))
    equity = book.equity()
    # Cash follows the ledger's per-fill Decimal additions, rather than a
    # differently rounded subtraction of the two account-scale balances.
    balance = D(old_day['cash'])
    for leg in fills:
        balance += D(leg['gross']) - D(leg['fee'])
    realized = gross-fees
    round_net = gross - fees - D(entry['fee'])
    pending = [asdict(x) for x in book.pending_exits.values()]
    check(sum(leg['quantity'] for leg in fills) + lot_count == 4 and balance == book.cash
          and len(suffix['closed']) == int(not lot_count), 'ATTRIBUTION')
    if not lot_count:
        closed, = suffix['closed']
        check(round_net == D(closed['net']) and closed['legs'] == [entry['fill_id'], *(leg['fill_id'] for leg in fills)]
              and book.cash == equity and not pending, 'COMPLETED_ROUND_ATTRIBUTION')
    terminal_settlement = (run.daily[-1] if run.daily[-1]['day'] == bar.trading_day else None)
    if terminal_settlement is not None:
        check(terminal_settlement['at'] == bar.bar_end, 'SETTLEMENT_CLOCK')
    at = bar.bar_end
    return dict(protocol=PLAN, policy=POLICY,
                prefix=dict(receipt=PREFIX, input_tape=PREFIX_FOLD, execution=walk.TERMS[3],
                            byte_identical=True, run_id=book.run_id, minutes=start,
                            fills=len(frozen['fills']), order_events=len(frozen['order_events']),
                            management=len(frozen['management']), daily=len(frozen['daily']), terminal=old_day,
                            position=frozen['positions'][0], pending=frozen['pending'],
                            handovers=frozen['projections']['management_handovers']),
                source=dict(tape=NEXT_FOLD, execution=NEXT_TERMS, segment=segment_sha, management=physical.identity,
                            allowed_through=max(settlements), scoped_minutes=len(minutes), consumed_minutes=len(consumed),
                            first_bar_end=consumed[0].execution.bar.bar_end, last_bar_end=at,
                            turnover_gaps_at=[t for t in turnover_gaps if t <= at],
                            consumed_minute_sha256=payload_hash([m.execution.bar.source_identity for m in consumed])),
                position=dict(status='OPEN_AT_BOUNDARY' if lot_count else 'NATURAL_CLEAR', contract=CONTRACT,
                              entry=entry, exit_legs=fills, remaining=lot_count, pending=pending,
                              inventory=asdict(end_position) if end_position else None,
                              gross=gross, total_fee=fees+D(entry['fee']), exit_fee=fees,
                              net=round_net if not lot_count else None, realized_since_entry=round_net,
                              close_floating=equity-book.cash, last_bar_close=bar.close, as_of=at,
                              last_trading_day=bar.trading_day, terminal_settlement=terminal_settlement),
                account=dict(cash=book.cash, minute_equity=equity, realized_extension=realized,
                             delta_from_prefix_close_equity=equity-D(old_day['close_equity']),
                             delta_from_prefix_settled_equity=equity-D(old_day['equity']),
                             last_daily=run.daily[-1], drawdown=run.dd),
                suffix=suffix, ledger_replayed=True)


if __name__ == '__main__':
    print(base.entry.store(OUTPUT, report()))
