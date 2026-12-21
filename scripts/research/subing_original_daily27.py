"""P8 three-day sensitivity on separate given JM2605 daily positions."""
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date
from decimal import Decimal
from itertools import chain
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk27 as rules
from guiyi_quant.subing_original.account import MinuteBatch, OpenRequest, SubmitExit, SubmitOpenings
from guiyi_quant.subing_original.exits import ExitObservation, ExitObligation, ExitState, evaluate_exit
from guiyi_quant.subing_original_discipline import SessionProof
from scripts.research import subing_original_risk17 as archive
from scripts.research import subing_original_risk27 as ledger
from scripts.research import subing_original_training_chain as training


D = Decimal
CONTRACT = 'JM2605'
TICK = rules.TICK


def _prepared():
    _, frames, since, sources = training.load_inputs()
    report, _, commands = archive._loads()
    proofs, good, windows = training._scope(frames, since, training.THROUGH, report['minute_days'])
    days = tuple(sorted(proofs))
    if len(days) != 43 or set(days) != good:
        raise ValueError('DAILY27_ARCHIVE_SCOPE')
    minutes = defaultdict(list)
    for command in commands:
        if isinstance(command, MinuteBatch):
            row, = command.rows
            bar = row.execution.bar
            if (bar.physical_contract, bar.product, row.active_rank1, bar.observation_eligible) != (
                    CONTRACT, 'jm', True, True) or bar.confirmed_at != bar.bar_end or row.received_at != bar.bar_end:
                raise ValueError('DAILY27_PHYSICAL_MINUTE')
            minutes[bar.trading_day].append(row)
    daily = {date.fromisoformat(row['trading_day']): row for row in frames['1d']
             if since <= date.fromisoformat(row['trading_day']) <= training.THROUGH}
    if set(daily) != good or set(minutes) != good:
        raise ValueError('DAILY27_DAILY_MINUTE_COVERAGE')
    for day in days:
        rows = [row.execution.bar for row in minutes[day]]
        r = daily[day]
        endpoints = {at: w for w in windows[day] for at in training.expected_intraday_ends((w,), '1m')}
        if (tuple(b.bar_end for b in rows) != tuple(endpoints) or training.end(r) != rows[-1].bar_end
                or any(b.session_open_at != endpoints[b.bar_end].start or
                       b.session_close_at not in (endpoints[b.bar_end].end, windows[day][-1].end) for b in rows)):
            raise ValueError('DAILY27_COMPLETED_SESSION_COVERAGE')
        actual = rows[0].open, max(b.high for b in rows), min(b.low for b in rows), rows[-1].close, sum(b.volume for b in rows)
        supplied = tuple(D(r[key]) for key in ('open', 'high', 'low', 'close', 'volume'))
        if actual != supplied or not D(str(r['ema'])).is_finite():
            raise ValueError('DAILY27_INDEPENDENT_DAILY_MINUTE_DRIFT')
    calendar = tuple(rules.InstrumentDay(CONTRACT, tuple(
        SessionProof(day, w.start, w.end, windows[day][0].start - TICK, proofs[day]['source_sha256'])
        for w in windows[day])) for day in days)
    return days, daily, minutes, calendar, archive.sizing._policy(report), sources


def _gross_net(book, position, minute):
    bar = minute.execution.bar
    sign = 1 if position.side == 'LONG' else -1
    gross = sum((bar.close - lot.price) * lot.quantity * sign * minute.execution.facts.multiplier
                for lot in position.lots)
    return gross, gross + sum((fill.gross - fill.fee for fill in book.round_legs[CONTRACT]), D(0))


def _ema_exit(book, state, side, minute, daily, *, mirror_short):
    bar = minute.execution.bar
    state = state or ExitState(book.positions[CONTRACT].position_id, 'jm', CONTRACT, side, '1d',
                              book.round_legs[CONTRACT][0].fill_at)
    close = ExitObservation('jm', CONTRACT, '1d', bar.bar_end, bar.bar_end + TICK, bar.close, None, None,
                            ema21=D(str(daily['ema'])))
    position = book.positions[CONTRACT]
    if side == 'LONG':
        decision = evaluate_exit(state, close, quantity=position.quantity)
        if decision.intent is not None:
            book.apply(SubmitExit(decision.intent))
        return decision.state
    if mirror_short and close.close > close.ema21:
        book.apply(SubmitExit(ExitObligation(
            f'{position.position_id}:DAILY_SHORT_EMA_SENSITIVITY:{bar.bar_end.isoformat()}',
            position.position_id, CONTRACT, 'CLEAR', position.quantity, position.quantity, close.confirmed_at,
            ('DAILY_SHORT_EMA_SENSITIVITY',), (daily['bar_end'],))))
    return state


def _case(prepared, seed, *, mirror_short=False):
    days, daily, minutes, calendar, policy, sources = prepared
    r, at = daily[seed], training.end(daily[seed])
    ema, close = D(str(r['ema'])), D(r['close'])
    side = 'LONG' if close > ema else 'SHORT' if close < ema else None
    row = dict(seed=seed, endpoint=at, side=side, seed_close=close, seed_ema21=ema, mirror_short_ema=mirror_short)
    if side is None:
        return dict(row, status='EMA_EQUAL_NO_GIVEN_DIRECTION')
    lane = 'short-ema-sensitivity' if mirror_short else 'known-protection'
    book = rules.Account(f'daily27:{seed}:{lane}', policy, calendar=calendar)
    book.apply(MinuteBatch((minutes[seed][-1],)))
    identity = f'{book.run_id}:GIVEN_DAILY_{side}'
    basis = rules.Basis(CONTRACT, side, '1d', at, ema, payload_hash((sources['1d.json'], r)))
    plan = book.estimate(basis)
    row['p6'] = asdict(plan)
    if plan.status != 'P6_RISK_ESTIMATED':
        return dict(row, status=plan.status)
    book.apply(basis)
    req = OpenRequest(identity, 'jm', CONTRACT, side, plan.target_lots, at + TICK, plan.formula_price,
                      basis.source_identity, protective_stop=True)
    book.apply(SubmitOpenings(req.confirmed_at, (req,)))
    points, marks, state, protection = [], [], None, None
    status = 'OPEN_PENDING_AT_ARCHIVE_END'
    for minute in chain.from_iterable(minutes[day] for day in days if day > seed):
        bar = minute.execution.bar
        book.apply(MinuteBatch((minute,)))
        position = book.positions.get(CONTRACT)
        if position is None:
            if book.fills:
                status = 'PROTECTION_SETTLED'
                break
            if not book.pending_opens:
                status = 'OPEN_NOT_FILLED'
                break
            continue
        order = book.pending_exits.get(CONTRACT)
        if order is None and book.expects_management_close(CONTRACT):
            d1 = daily[bar.trading_day]
            source = payload_hash((sources['1d.json'], d1))
            book.apply(rules.ManagementClose(position.position_id, CONTRACT, '1d', bar.bar_end,
                                             bar.bar_end + TICK, D(d1['close']), source))
            if not book.pending_exits:
                state = _ema_exit(book, state, side, minute, d1, mirror_short=mirror_short)
            order = book.pending_exits.get(CONTRACT)
            if order is None:
                gross, net = _gross_net(book, position, minute)
                point = rules.DurationPoint(bar.bar_end, gross, net)
                points.append(point)
                marks.append(dict(asdict(point), trading_day=bar.trading_day, close=bar.close, ema21=D(str(d1['ema'])),
                                  quantity=position.quantity, source_identity=source))
        if order is not None and protection is None:
            protection = dict(asdict(order), completed_auditable_days_before_order=len(points))
        if len(points) == 3:
            status = 'THREE_DAYS_AUDITABLE'
            break
        status = 'PROTECTION_PENDING_AT_ARCHIVE_END' if protection else 'FEWER_THAN_THREE_DAYS_AT_ARCHIVE_END'
    branch = rules.duration_branches('1d', points)
    executable = [f'{metric}:{mode}' for metric, modes in branch.get('branches', {}).items()
                  for mode, passing in modes.items() if passing]
    receipt = None
    if status == 'THREE_DAYS_AUDITABLE' and executable:
        final_day = book.day
        following = next((day for day in days if day > final_day), None)
        receipt = _conditional_receipt(book, minutes.get(following, ()), executable)
    return dict(row, status=status, fills=[asdict(fill) for fill in book.fills],
                marks=marks, protection=protection, branch=branch,
                conditional_receipt=receipt,
                order_receipts=[asdict(order) for order in book.order_events],
                journal_sha256=payload_hash([ledger.record(command) for command in book.tape]))


def _conditional_receipt(book, minutes, executable):
    prefix = ledger.projection(book)
    clone = ledger.restore(book.run_id, book.policy, map(ledger.record, book.tape), calendar=book.calendar)
    if prefix != ledger.projection(clone) or clone.pending_exits:
        raise ValueError('DAILY27_CONDITIONAL_PREFIX')
    owned = clone.positions[CONTRACT]
    at = clone.last_at + TICK
    identity = f'{owned.position_id}:P8_DAILY_CONDITIONAL:{at.isoformat()}'
    clone.apply(SubmitExit(ExitObligation(identity, owned.position_id, CONTRACT, 'CLEAR', owned.quantity,
                                          owned.quantity, at, ('P8_3D_CONDITIONAL',), (ledger.P8_P10_SHA,))))
    count = len(clone.fills)
    for minute in minutes:
        clone.apply(MinuteBatch((minute,)))
        if not clone.positions:
            break
    fills = clone.fills[count:]
    if any(fill.fill_at <= at or fill.decision_id != identity for fill in fills) or ledger.projection(book) != prefix:
        raise ValueError('DAILY27_CONDITIONAL_EXECUTION')
    remaining = clone.positions[CONTRACT].quantity if clone.positions else 0
    return dict(status='SETTLED' if not remaining else 'PENDING', submitted_at=at,
                reasons=executable, remaining=remaining, fills=[asdict(fill) for fill in fills])


def _summarize(cases):
    return dict(
        outcomes=Counter(row['status'] for row in cases),
        protected=Counter(reason for row in cases if row.get('protection') for reason in row['protection']['reasons']),
        qualified=Counter(
            f'{metric}:{mode}:{str(value).lower()}'
            for row in cases if row['status'] == 'THREE_DAYS_AUDITABLE'
            for metric, branches in row['branch']['branches'].items() for mode, value in branches.items()
        ),
    )


def replay():
    source = _prepared()
    days, _, minute_rows, _, _, hashes = source
    cases = [_case(source, day) for day in days]
    mirror = [_case(source, row['seed'], mirror_short=True) for row in cases if row['side'] == 'SHORT']
    return _wire(dict(
        scope='GIVEN_JM2605_DAILY_RESEARCH_ONLY', window=(days[0], days[-1]),
        verified_daily=len(days), verified_physical_minutes=sum(map(len, minute_rows.values())),
        sources=hashes, answer_sha256=ledger.P8_P10_SHA, owner_p8=ledger._answer()['P8'],
        seed_rule='ACTUAL_DAILY_CLOSE_SIDE_OF_OPENING_EMA21_GIVEN_NOT_SIGNAL',
        daily_basis='THREE_COMPLETED_HELD_TRADING_DAYS_COUNTED_AFTER_ANY_HIGHER_PRIORITY_PROTECTION',
        management='P6_P7_P9_PLUS_REVIEWED_JM_LONG_DAILY_EMA',
        pnl_axes=('REMAINING_GROSS_MARK', 'ROUND_TO_DATE_NET_PAID_FEES'),
        summary=_summarize(cases), cases=cases,
        short_ema_sensitivity=dict(summary=_summarize(mirror), cases=mirror),
        autonomous_entries=0, independent_score=None,
    ))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, indent=2))
