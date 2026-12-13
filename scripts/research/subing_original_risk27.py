"""Recompute P8–P10 against the opened JM2605 research receipts."""
from collections import Counter, defaultdict
from dataclasses import asdict, replace
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_entry27 as a20
from guiyi_quant import subing_original_risk27 as account
from guiyi_quant.subing_original.account import MinuteBatch, SubmitExit
from guiyi_quant.subing_original.decision import apply_account_protection
from guiyi_quant.subing_original.exits import ExitObligation
from guiyi_quant.subing_original.holding import HandoverApproval, HoldingObservation
from scripts.research import subing_original_close24 as tail
from scripts.research import subing_original_holding24 as shorts
from scripts.research import subing_original_long24 as longs
from scripts.research import subing_original_risk24 as old
from scripts.research import subing_original_shared_signals as scans


DT = datetime.fromisoformat
D = Decimal
P8_P10_SHA = 'da92d8d9bfe9f83eff43b848cc4bd6c7e20349ead45ce0445b6a5343c23e57ba'
ROOT = Path(__file__).resolve().parents[2]
CONTRACT = longs.CONTRACT
TICK = account.TICK
record = old.record


def _command(raw):
    value = raw['value']
    match raw['kind']:
        case 'ManagementClose':
            return account.ManagementClose(**{**value, 'bar_end': DT(value['bar_end']),
                                              'confirmed_at': DT(value['confirmed_at']),
                                              'close': D(value['close'])})
        case 'ManagementHandover':
            a, t = value['approval'], value['target']
            return account.ManagementHandover(
                HandoverApproval(**{**a, 'target_bar_end': DT(a['target_bar_end']), 'known_at': DT(a['known_at'])}),
                HoldingObservation(**{**t, 'bar_end': DT(t['bar_end']), 'confirmed_at': DT(t['confirmed_at'])}),
            )
        case _:
            return old._command(raw)


def projection(book):
    return old.projection(book) | _wire(dict(
        execution_version=account.VERSION,
        management_closes=[dict(command=asdict(command), status=status, obligation=asdict(exit) if exit else None)
                           for command, status, exit in book.management_closes.values()],
        management_handovers={key: asdict(period) for key, period in book.management_handovers.items()},
    ))


def restore(run_id, policy, records, *, calendar=()):
    book = account.Account(run_id, policy, calendar=calendar)
    for raw in records:
        book.apply(_command(raw))
    return book


def _answer():
    raw = (ROOT / 'output/subing-original-owner-review' / (P8_P10_SHA + '.txt')).read_bytes()
    if sha256(raw).hexdigest() != P8_P10_SHA:
        raise ValueError('RISK27_OWNER_SOURCE_DRIFT')
    approved = {key: next(line[len(key)+3:] for line in raw.decode().splitlines() if line.startswith(f'[{key}] '))
                for key in ('P8', 'P9', 'P10')}
    if approved['P9'] != '等当前管理周期收盘确认':
        raise ValueError('RISK27_OWNER_MANAGEMENT_CLOCK')
    return approved


class LongReplay(longs.Replay):
    def __init__(self, prepared, *, reverse_management=False):
        super().__init__(prepared)
        policy = 'p9-a20' if reverse_management else 'p9'
        self.account = account.Account(f'jm2605-conditional-long27-{policy}', self.account.policy, calendar=self.calendar)
        self.reverse_management = reverse_management
        self.reverse_rows = []

    def _manage(self, minute, frequency, at):
        book, state = self.account, self.state
        position = book.positions[CONTRACT]
        if not book.expects_management_close(CONTRACT):
            return
        old_frequency = state.period.active_frequency
        if (frequency, at) not in self.verified or book.management_period(CONTRACT) != state.period:
            raise ValueError('RISK27_LONG_HOLDING_PROVENANCE')
        previous, current = self.market[at][frequency]
        source = payload_hash((frequency, current, minute.execution.bar.source_identity))
        stamp = minute.received_at + TICK
        book.apply(account.ManagementClose(position.position_id, CONTRACT, frequency, at, stamp,
                                           D(current['close']), source))
        pending = book.pending_exits.get(CONTRACT)
        if pending and pending.reasons == (account.REASON,):
            self.state = apply_account_protection(state, pending)
            self.management.append(dict(at=at, frequency=frequency, status='EXIT_INTENT',
                                        reasons=pending.reasons, position_quantity=position.quantity))
            return
        point = scans._cross(previous, current) if self.reverse_management else None
        adverse = point is not None and point[0] == 'DEATH'
        if adverse:
            # The legacy continuation can hand over inside this same evaluation.
            # Resolve protections first on the current period, with handover suppressed.
            progress = replace(state.holding_progress, qualified_run=0)
            self.state = replace(state, holding_progress=progress)
        super()._manage(minute, frequency, at)
        if self.state.period.active_frequency == old_frequency:
            if adverse:
                self._reverse(frequency, stamp, source)
            return
        period = self.state.period
        upper_end = max(end for end, frames in self.market.items()
                        if end < at and period.active_frequency in frames)
        _, upper = self.market[upper_end][period.active_frequency]
        target = HoldingObservation('jm', CONTRACT, period.active_frequency, upper_end, upper_end + TICK,
                                    D(upper['close']) > D(str(upper['ema'])))
        approval = HandoverApproval(period.handover_evidence_id, position.position_id, 'jm', CONTRACT,
                                    old_frequency, period.active_frequency, upper_end, stamp)
        book.apply(account.ManagementHandover(approval, target))

    def _reverse(self, frequency, stamp, source):
        book, state = self.account, self.state
        pending = book.pending_exits.get(CONTRACT)
        status = a20.management_reverse_action(
            quantity=state.quantity, position_side='LONG', active_frequency=state.period.active_frequency,
            completed_frequency=frequency, cross_side='SHORT', existing_exit=pending is not None)
        view = dict(at=book.last_at, status=status, frequency=frequency,
                    remaining=state.quantity, existing_exit=pending.intent_id if pending else None)
        self.reverse_rows.append(view)
        if status != 'REDUCE_ONE':
            return
        key = state.exit_state.position_id
        obligation = ExitObligation(f'{key}:A20_ACTIVE_MACD_REVERSE:{book.last_at.isoformat()}', key, CONTRACT,
                                    'REDUCE', 1, 1, stamp, ('A20_ACTIVE_MACD_REVERSE_REDUCE_ONE',),
                                    (P8_P10_SHA, source))
        book.apply(SubmitExit(obligation))
        progress = replace(state.holding_progress, qualified_run=0, handover_blocked=True)
        self.state = replace(state, exit_state=replace(state.exit_state, pending=obligation), holding_progress=progress)
        view['order'] = obligation.intent_id


def _fill_values(book):
    return [dict(at=f.fill_at, side=f.side, action=f.action, lots=f.quantity, price=f.price, gross=f.gross, fee=f.fee)
            for f in book.fills]


def _p9(prepared):
    first = longs.Replay(prepared).drive()
    new = LongReplay(prepared).drive()
    combined = LongReplay(prepared, reverse_management=True).drive()
    return dict(crosses=len(new.candidates), market_sha256=prepared[1], baseline_fills=_fill_values(first.account),
                baseline_cash=first.account.cash, old_pauses=first.pauses,
                p9_only=_long_summary(prepared, new), p9_a20=_long_summary(prepared, combined))


def _long_summary(prepared, new):
    book = new.account
    if book.last_at != prepared[2][-1].received_at or new.state.quantity != (book.positions[CONTRACT].quantity
                                                                           if CONTRACT in book.positions else 0):
        raise ValueError('RISK27_LONG_RECONCILIATION')
    tapes = [record(cmd) for cmd in book.tape]
    clone = restore(book.run_id, book.policy, tapes, calendar=book.calendar)
    if projection(clone) != projection(book):
        raise ValueError('RISK27_LONG_RESTART')
    return dict(complete_closes=len(book.management_closes),
                management=Counter(status for _, status, _ in book.management_closes.values()),
                fills=_fill_values(book), cash=book.cash, pauses=new.pauses,
                restart_sha256=payload_hash(projection(clone)), reverse_reviews=new.reverse_rows,
                protection_triggers=[asdict(exit) for _, _, exit in book.management_closes.values() if exit],
                daily_risk_triggers=book.day_loss_triggers)


def _p8():
    data = tail.old.old._archive()
    minutes, clocks, _, _, hashes = data
    day = date(2026, 1, 22)
    clock = clocks[day]['60m']
    scenario = shorts.Scenario('60m', clock.management_ends[0], None, ('REVIEW11_P8_GIVEN_SHORT',))
    study = shorts.Study(data, scenario, namespace='risk27-p8')
    marks, points, completed = [], [], set(clock.management_ends)
    for at in clock.minute_ends:
        if study.finish is None:
            study.step(study.index[at])
        book = study.account
        position = book.positions.get(CONTRACT)
        if position is None:
            continue
        if book.last_at != at:
            raise ValueError('RISK27_DURATION_CLOCK')
        row = book.marks[CONTRACT]
        gross = sum((lot.price - row.execution.bar.close) * lot.quantity * row.execution.facts.multiplier
                    for lot in position.lots)
        net = gross + sum((fill.gross - fill.fee for fill in book.round_legs[CONTRACT]), D(0))
        clock_text = at.astimezone(tail.old.rule.LOCAL).strftime('%H:%M')
        if at in completed and at > book.round_legs[CONTRACT][0].fill_at:
            points.append(account.DurationPoint(at, gross, net))
        if clock_text in (*tail.CLOCKS, '15:00'):
            marks.append(dict(at=at, wall_clock=clock_text, gross_remaining=gross, net_round_mark=net,
                              completed_management_bar=at in completed, source=row.execution.bar.source_identity,
                              comparison=account.duration_branches('60m', points)))
    if ([row['gross_remaining'] for row in marks[:3]] != [D(0), D(0), D(-240)]
            or [row['net_round_mark'] for row in marks[:2]] != [D('-27.048')] * 2):
        raise ValueError('RISK27_REVIEW11_P8_PRICE_DRIFT')
    branches = account.duration_branches('60m', points)
    execution = _p8_exit(study.account, minutes, points[-1].end) if (
        branches['status'] == 'COMPARE_PNL_BASES'
        and all(b['current'] for b in branches['branches'].values())) else None
    return dict(market_sha256=hashes, given=True, opening_at=scenario.entry_at, physical_minutes=len(minutes),
                close_marks=marks, completed_60m=[asdict(p) for p in points],
                observed_branches=branches, conditional_current_mark_exit=execution,
                daily_branch='NO_OPENED_THREE_DAY_D1_MANAGEMENT_LEDGER')


def _p8_exit(book, minutes, at):
    if book.last_at != at or set(book.positions) != {CONTRACT}:
        raise ValueError('RISK27_DURATION_TERMINAL_MARK')
    recorded = book.pending_exits.get(CONTRACT)
    position = book.positions[CONTRACT]
    proposed = ExitObligation(
        f'{position.position_id}:P8_SIXTH_CURRENT_LOSS:{at.isoformat()}', position.position_id, CONTRACT,
        'CLEAR', position.quantity, position.quantity, at + TICK,
        ('P8_SIXTH_COMPLETED_60M_CURRENT_LOSS_CONDITIONAL',), (P8_P10_SHA,))
    condition = recorded if recorded and recorded.action == 'CLEAR' else proposed
    futures = tuple(minute for minute in minutes if minute.execution.bar.bar_end > at)
    next_day = futures[0].execution.bar.trading_day if futures else None
    suffix = tuple(minute for minute in futures if minute.execution.bar.trading_day == next_day)
    return dict(
        next_trading_day=next_day,
        existing_technical=_p8_receipt(book, recorded, suffix, as_of=at) if recorded else None,
        if_current_loss_clear_takes_precedence=_p8_receipt(book, condition, suffix, as_of=at),
        requires_precedence_review=recorded is not None and recorded.action == 'REDUCE',
    )


def _p8_receipt(book, obligation, suffix, *, as_of):
    branch = old.restore(book.run_id, book.policy, [record(c) for c in book.tape], calendar=book.calendar)
    if branch.pending_exits.get(CONTRACT) != obligation:
        branch.apply(SubmitExit(obligation))
    count = len(branch.fills)
    for minute in suffix:
        branch.apply(MinuteBatch((minute,)))
        if CONTRACT not in branch.pending_exits:
            break
    fills = branch.fills[count:]
    owned = branch.positions.get(CONTRACT)
    if any(f.decision_id != obligation.intent_id or f.fill_at <= as_of for f in fills):
        raise ValueError('RISK27_DURATION_EXECUTION_SCOPE')
    return dict(status='PENDING' if CONTRACT in branch.pending_exits else 'SETTLED',
                obligation=asdict(obligation), fills=[asdict(f) for f in fills], remaining=owned.quantity if owned else 0)


def _p10(prepared):
    minutes, calendar = prepared[2], prepared[6]
    minute_fields = tuple(type(minutes[0].execution.bar).__dataclass_fields__)
    by_session = defaultdict(list)
    for row in minutes:
        bar = row.execution.bar
        by_session[bar.trading_day, bar.session_open_at].append(row)
    results = []
    for day in calendar:
        for index, session in enumerate(day.sessions):
            rows = by_session.pop((session.trading_day, session.start))
            opened = session.start.astimezone(tail.old.rule.LOCAL)
            assessment = account.range_assessment(session, rows, as_of=session.end)
            results.append(dict(trading_day=session.trading_day, starts_at=opened, source=session.source_identity,
                                kind='TRADING_DAY_FIRST_SESSION' if index == 0 else 'LATER_SESSION',
                                early_daytime=opened.hour == 9 and opened.minute == 0, **assessment))
    if by_session:
        raise ValueError('RISK27_P10_UNCONSUMED_MINUTES')
    return dict(sessions=results, statuses=Counter(item['status'] for item in results),
                anchor_policy='EACH_SESSION_SEPARATE_OBSERVATION_NO_RESET_RULE',
                displayed_average='DISPLAYED_INTRADAY_AVERAGE_NOT_ARCHIVED',
                sealed_minute_fields=tuple(sorted(minute_fields)),
                action=None)


def replay():
    answers = _answer()
    prepared = longs._prepared()
    return _wire(dict(policy=account.VERSION, answers_sha256=P8_P10_SHA, answers=answers, scope=longs.SCOPE,
                      code_sha256={str(Path(path).resolve().relative_to(ROOT)): sha256(Path(path).read_bytes()).hexdigest()
                                   for path in (__file__, account.__file__, a20.__file__)},
                      p8=_p8(), p9=_p9(prepared), p10=_p10(prepared), independent_score=None))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, indent=2))
