"""Audit all archived JM2605 short structure outcomes without promoting chart hypotheses."""
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from decimal import Decimal as D
from hashlib import sha256
import json
from pathlib import Path

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_holding22 as rule
from guiyi_quant.subing_original.account import OriginalAccount, ResearchPolicy, SubmitExit, replay_account
from guiyi_quant.subing_original.exits import ExitObservation
from guiyi_quant.subing_original.holding import HandoverApproval, HoldingObservation
from scripts.research import subing_original_holding17 as archive
from scripts.research import subing_original_holding22 as previous
from scripts.research import subing_original_short_structure as geometry
from scripts.research.subing_original_account_journal import _command, _record, projection
from scripts.research.subing_original_chain_check import read


CONTRACT = 'JM2605'
ROOT = previous.ROOT
STRUCTURE_SHA = previous.OLD_BOX_SHA
FREQS = archive.FREQS
DT = datetime.fromisoformat
SCOPE = 'OPENED_JM2605_CONDITIONAL_OFFLINE_NO_INDEPENDENT_SCORE'


@dataclass(frozen=True)
class Plan:
    identity: str
    frequency: str
    entry_at: datetime
    target: datetime
    box: geometry.short.BoxBreak | None = None
    bottom: geometry.short.BottomCandidate | None = None
    # This hypothetical authorizes only the replay branch, never the base path.
    give_handover: bool = False


def _load():
    data = archive._archive()
    _, _, warm, factors, source = data
    frozen = json.loads(read(geometry.OUTPUT, STRUCTURE_SHA))
    if frozen['market_sha256'] != source:
        raise ValueError('HOLDING23_ARCHIVE_IDENTITY')
    points = {}
    for freq in FREQS:
        rows = tuple(geometry._input_bars(factors[freq].values(), freq))
        rows = (replace(rows[0], previous_bar_end=warm[freq][-1].bar_end), *rows[1:])
        warmed, _ = geometry._scan(freq, warm[freq])
        final, evolved = geometry._scan(freq, rows, warmed)
        archived = [asdict(point) for point in evolved if any(getattr(point, name) is not None for name in geometry.EVENTS)]
        if _wire(archived) != frozen['periods'][freq]['all_event_points']:
            raise ValueError('HOLDING23_FROZEN_STRUCTURE_DRIFT')
        # Independently clip the physical factor stream at each published structure.
        for cursor, point in enumerate(evolved):
            if point.later_golden_cross is not None or point.box_reentry is not None:
                _prefix(freq, rows, warmed, evolved, final, cursor)
        points[freq] = {point.bar_end: point for point in evolved}
    return data, points


def _prefix(freq, rows, warm, full, final, index):
    state, prefix = geometry._scan(freq, rows[:index + 1], warm)
    restored, suffix = geometry._scan(freq, rows[index + 1:], state)
    if prefix != full[:index + 1] or suffix != full[index + 1:] or restored != final:
        raise ValueError('HOLDING23_STRUCTURE_PREVIEW_OR_RESUME')


def _bounds(box):
    proof = box.box.lower_proof
    return rule.short.RangeReentry(proof.contract, proof.frequency, proof.lower, box.box.upper,
                                   proof.confirmed_at, box.bar_end, box.close,
                                   'GIVEN_RESEARCH_BOX:' + box.identity)


def _strict_upper(factors, frequency, before):
    upper = archive.HIGHER.get(frequency)
    if upper is None:
        return None
    endpoints = tuple(factors[upper])
    i = bisect_left(endpoints, before) - 1
    if i < 1:
        return None
    at = endpoints[i]
    row, previous_row = factors[upper][at], factors[upper][endpoints[i-1]]
    close, ema, prior_ema = D(row['close']), D(str(row['ema'])), D(str(previous_row['ema']))
    dif, dea = D(str(row['dif'])), D(str(row['dea']))
    return dict(frequency=upper, at=at, close=close, ema=ema, previous_ema=prior_ema,
                dif=dif, dea=dea, supports=close < ema < prior_ema and dif < dea)


def _frame(held, box, minute, prior_minute, market, previous_row):
    tick = archive.bridge.TICK
    bar, prev = minute.execution.bar, prior_minute.execution.bar
    if (market['trading_day'], D(market['close']), D(previous_row['close'])) != (str(bar.trading_day), bar.close, prev.close):
        raise ValueError('HOLDING23_ARCHIVED_ENDPOINT_PRICE')
    fact = ExitObservation('jm', CONTRACT, held.basis[2], bar.bar_end, minute.received_at + tick, bar.close,
                           prev.bar_end, D(previous_row['low']), D(previous_row['high']), D(str(market['ema'])))
    return rule.short.ShortHoldingFrame(fact, bar.trading_day, True, prior_minute.received_at + tick,
                                       range_reentry=box)


def _gold(frame, row, previous_row):
    bar = frame.bar
    return rule.GoldenCross(bar.contract, bar.frequency, bar.bar_end, bar.confirmed_at, bar.previous_bar_end,
                            float(previous_row['dif']), float(previous_row['dea']), float(row['dif']), float(row['dea']),
                            'FROZEN_TRAINING_MACD:' + bar.bar_end.isoformat())


def _given_bottom(plan, frame, position):
    source, bar = plan.bottom, frame.bar
    if (source.market_identity[:3] != (bar.product, bar.contract, bar.frequency)
            or (source.known_bar_end, source.known_at) != (bar.bar_end, bar.confirmed_at)
            or not position.opened_at < bar.bar_end
            or not source.prior.bar_end < source.recent.bar_end < bar.bar_end
            or not source.recent.low < source.prior.low or not source.prior.dif < source.recent.dif < 0):
        raise ValueError('HOLDING23_BOTTOM_PREFIX')
    return rule.short.BottomDivergence(bar.contract, bar.frequency, bar.bar_end, bar.confirmed_at,
                                       'UNATTESTED_RESEARCH_BOTTOM:' + source.identity)


def _checkpoint(account):
    commands = json.loads(json.dumps([_record(command) for command in account.tape]))
    restored = replay_account(account.run_id, account.policy, (_command(row) for row in commands))
    if projection(restored) != projection(account):
        raise ValueError('HOLDING23_ACCOUNT_RESTORE_PREFIX')
    return restored


def _account_clear(cursor, position):
    state = position.decision
    pending = state.exit_state.pending if state.exit_state is not None else None
    if (state.quantity != cursor.position.decision.quantity or pending is None
            or pending.action != 'CLEAR' or pending.position_id != cursor.basis[0]
            or pending.contract != cursor.basis[1]):
        raise ValueError('HOLDING23_RECEIPT_SCOPE')
    return replace(cursor, position=position, safe_handover_run=0)


def _handover_ready(step, previous_run):
    held = step.state.position.decision.exit_state
    return (held is not None and held.pending is None and step.state.safe_handover_run >= 6
            and step.state.safe_handover_run == previous_run + 1)


def _replay(data, plan, *, stop=None, transfer_slots=frozenset()):
    tape, clocks, _, markets, _ = data
    indexed = {minute.execution.bar.bar_end: minute for minute in tape}
    timeline = tuple(indexed)
    first_day = indexed[plan.entry_at].execution.bar.trading_day
    day_clock = clocks[first_day][plan.frequency]
    first = bisect_left(timeline, day_clock.minute_ends[0])
    end = min(stop or timeline[min(len(timeline)-1, bisect_right(timeline, plan.target)+2)], timeline[-1])
    book = OriginalAccount('holding23:' + plan.identity, ResearchPolicy(('jm',)))
    engine = archive.bridge.GivenShortReplay(book, 'jm', CONTRACT, day_clock)
    previous_end = {f: dict(zip(tuple(rows)[1:], tuple(rows)[:-1], strict=True)) for f, rows in markets.items()}
    cursor = checkpoint = hypothetical_bottom = transfer = None
    management = []
    box = _bounds(plan.box) if plan.box is not None else None
    for minute in tape[first:]:
        b = minute.execution.bar
        at = b.bar_end
        if at > end:
            break
        if engine.clock.trading_day != b.trading_day:
            engine.clock = clocks[b.trading_day][engine.frequency]
            engine.minutes = {}
        prior_count = len(book.fills)
        engine.apply_minute(minute)
        if at == plan.entry_at:
            engine.request_given_short(quantity=4, risk_stop=b.close + D(10))
        for fill in book.fills[prior_count:]:
            cursor = (rule.start_short(engine.position, fill) if fill.action == 'OPEN'
                      else rule.apply_short_fill(cursor, fill))
        if cursor is None:
            continue
        if cursor.position.decision != engine.state:
            # The bridge can install a stronger account-level protection. Adopt
            # only that monotone, independently validated account transition.
            cursor = _account_clear(cursor, engine.position)
        frequency = engine.frequency
        if not engine.state.quantity or at not in previous_end[frequency]:
            continue
        prev = previous_end[frequency][at]
        if prev not in indexed or prev >= at:
            raise ValueError('HOLDING23_PREVIOUS_CLOCK')
        market, old = markets[frequency][at], markets[frequency][prev]
        frame = _frame(cursor, box, minute, indexed[prev], market, old)
        hypothetical = None
        if plan.bottom is not None:
            if plan.bottom.known_bar_end == at:
                hypothetical_bottom = _given_bottom(plan, frame, cursor.position)
                # Validate on its own first-known root. The result never drives the account.
                rule.advance_short(cursor, replace(frame, bottom_divergence=hypothetical_bottom))
            if plan.target == at and hypothetical_bottom is not None:
                conditional = rule.advance_short(replace(cursor, candidate_bottom=hypothetical_bottom), frame,
                                                 golden=_gold(frame, market, old))
                hypothetical = dict(owner_attested=False, used_to_submit=False, reasons=conditional.reasons,
                                    action=conditional.exit.action if conditional.exit else None,
                                    quantity=conditional.exit.quantity if conditional.exit else None)
        previous_run = cursor.safe_handover_run
        step = rule.advance_short(cursor, frame)
        cursor = step.state
        if step.status == 'EXIT_INTENT':
            book.apply(SubmitExit(step.exit))
            if checkpoint is None:
                checkpoint = _checkpoint(book)
        higher = None
        if transfer is None and _handover_ready(step, previous_run):
            upper = _strict_upper(markets, frequency, at)
            if upper is not None and (not plan.give_handover or at in transfer_slots):
                lot_price = book.positions[CONTRACT].lots[0].price
                gross = sum((lot.price - b.close) * lot.quantity * minute.execution.facts.multiplier
                            for lot in book.positions[CONTRACT].lots)
                upper_known = indexed[upper['at']].received_at + archive.bridge.TICK
                if upper['supports'] and gross > 0 and upper_known < frame.bar.confirmed_at:
                    higher = dict(before=frequency, examined_at=at, upper=upper, gross=gross, given_open_price=lot_price,
                                  last_confirmed_at=frame.bar.confirmed_at, mark_at=b.bar_end,
                                  upper_known=upper_known, actual_approval=None, default_active=frequency,
                                  given_approval_used=False, qualifying_run=cursor.safe_handover_run)
                    if plan.give_handover:
                        target = HoldingObservation('jm', CONTRACT, upper['frequency'], upper['at'], upper_known, True)
                        given = HandoverApproval('GIVEN_APPROVAL_CONDITIONAL_REPLAY', cursor.basis[0], 'jm', CONTRACT,
                                                 frequency, target.frequency, target.bar_end, frame.bar.confirmed_at)
                        cursor, accepted = rule.record_short_handover(cursor, at=frame.bar.confirmed_at, target=target,
                                                                     gross_floating=gross, mark_at=frame.bar.bar_end,
                                                                     approval=given)
                        if accepted.status != 'HANDOVER':
                            raise ValueError('HOLDING23_GIVEN_HANDOVER_FAILURE')
                        engine.frequency = accepted.period.active_frequency
                        engine.clock = clocks[b.trading_day][engine.frequency]
                        higher['given_approval_used'] = True
                        higher['given_basis_after'] = engine.frequency
                        higher['counter_after'] = cursor.safe_handover_run
                    transfer = higher
        engine.position, engine.state = cursor.position, cursor.position.decision
        if (engine.state.exit_state.pending != book.pending_exits.get(CONTRACT)
                or book.positions[CONTRACT].quantity != engine.state.quantity):
            raise ValueError('HOLDING23_ACCOUNT_OBLIGATION_PARITY')
        management.append(dict(at=at, day=b.trading_day, period=frequency, close=b.close,
                               ema=frame.bar.ema21, previous_high=frame.bar.previous_high, quantity=engine.state.quantity,
                               action=step.exit.action if step.status == 'EXIT_INTENT' else None,
                               queued_or_kept=asdict(step.exit) if step.exit else None, reasons=step.reasons,
                               box_run=cursor.box_inside_run, handover_run=cursor.safe_handover_run,
                               hypothetical_bottom=hypothetical))
    if checkpoint is not None:
        for command in book.tape[len(checkpoint.tape):]:
            checkpoint.apply(command)
        if projection(checkpoint) != projection(book):
            raise ValueError('HOLDING23_ACCOUNT_RESTORE_END')
    if plan.bottom is not None and any(
        'UNATTESTED_RESEARCH_BOTTOM:' in source
        for command in book.tape if isinstance(command, SubmitExit) for source in command.obligation.evidence_ids
    ):
        raise ValueError('HOLDING23_ASSUMED_SOURCE_IN_LEDGER')
    return dict(plan=asdict(plan), management=management, fills=[asdict(fill) for fill in book.fills],
                orders=[asdict(event) for event in book.order_events], position_remaining=cursor.position.decision.quantity
                if cursor else 0, account=projection(book), handover=transfer, cutoff=end,
                restart_checked=checkpoint is not None)


def _target_summary(path, at):
    observed = next((row for row in path['management'] if row['at'] == at), None)
    clear = next((row for row in path['management'] if row['action'] == 'CLEAR'), None)
    opened = [fill for fill in path['fills'] if fill['action'] == 'OPEN']
    closes = [fill for fill in path['fills'] if fill['action'] == 'CLEAR']
    if observed is not None:
        reason = 'TARGET_REACHED_WITH_POSITION'
    elif not opened:
        reason = 'GIVEN_OPEN_NOT_FILLED'
    elif closes and closes[-1]['fill_at'] <= at:
        reason = 'POSITION_CLEARED_BEFORE_TARGET'
    else:
        reason = 'TARGET_WITHOUT_VERIFIED_ACTIVE_POSITION'
    return dict(status=reason, on_target=observed, preceding_clear=clear,
                clear_fills=closes, given_open_fills=opened)


def _structure_cases(data, points):
    _, _, _, markets, _ = data
    boxes, bottoms = [], []
    for freq, period in points.items():
        rows = markets[freq]
        returned = [(point.box_reentry, point.bar_end) for point in period.values() if point.box_reentry is not None]
        for box, reentry in returned:
            first_top = next(((at, D(row['close']), D(str(row['ema']))) for at, row in rows.items()
                              if at > reentry and D(row['close']) > box.box.upper), None)
            at = first_top[0] if first_top is not None else next(reversed(rows))
            plan = Plan(f'box:{freq}:{box.bar_end.isoformat()}', freq, box.bar_end, at, box)
            path = _replay(data, plan)
            boxes.append(dict(path=path, observed_reentry_at=reentry, first_top=first_top,
                              isolated_top=bool(first_top is not None and first_top[1] <= first_top[2]),
                              result=_target_summary(path, at), owner_attested_box=False))
        for point in period.values():
            if point.later_golden_cross is None:
                continue
            bottom, at = point.later_golden_cross, point.bar_end
            earlier = [box for box, reentry in returned if box.bar_end < bottom.known_bar_end and reentry < at]
            box = max(earlier, key=lambda b: b.bar_end, default=None)
            requested = box.bar_end if box else bottom.recent.bar_end
            plan = Plan(f'bottom:{freq}:{at.isoformat()}', freq, requested, at, box, bottom)
            path = _replay(data, plan)
            bottoms.append(dict(path=path, measured_golden_at=at, measured_golden_row={
                key: rows[at][key] for key in ('close', 'ema', 'dif', 'dea')
            }, result=_target_summary(path, at), owner_attested_bottom=False))
    return boxes, bottoms


def _scheduled_upper(clocks, frequency):
    schedule = {}
    for day in sorted(clocks):
        clock = clocks[day][frequency]
        for end in clock.management_ends:
            start, _ = next(window for window in clock.sessions if window[0] < end <= window[1])
            schedule[end] = start
    return schedule


def _handover_cases(data):
    _, clocks, _, _, _ = data
    output = {}
    for frequency in ('15m', '30m'):
        examined = []
        first_base = first_blocked = first_given = None
        higher_period = archive.HIGHER[frequency]
        scheduled = _scheduled_upper(clocks, higher_period)
        higher_ends = tuple(scheduled)
        for day in sorted(clocks):
            ends = clocks[day][frequency].management_ends
            if len(ends) < 7:
                continue
            plan = Plan(f'handover:{frequency}:{day}', frequency, ends[0], ends[-1])
            base = _replay(data, plan, stop=ends[-1])
            examined.append(dict(day=day, opened=any(fill['action'] == 'OPEN' for fill in base['fills']),
                                 eligible=base['handover'] is not None,
                                 max_run=max((row['handover_run'] for row in base['management']), default=0)))
            if base['handover'] is None:
                continue
            proof = base['handover']
            if first_base is None:
                first_base = base
            # Select only joint endpoints whose next bucket opens in a new
            # session strictly after confirmation. This is a test fixture.
            slots = {a: b for a, b in zip(higher_ends[:-1], higher_ends[1:], strict=True)
                     if a in ends and a >= proof['examined_at']
                     and scheduled[b] > a + archive.bridge.TICK}
            if not slots:
                continue
            conditional = _replay(data, replace(plan, identity=plan.identity + ':conditional',
                                                target=max(slots.values()), give_handover=True),
                                   transfer_slots=frozenset(slots))
            if conditional['handover'] is None:
                if first_blocked is None:
                    first_blocked = conditional
                continue
            applied = conditional['handover']
            aligned = applied['examined_at']
            active = next(row for row in conditional['management'] if row['period'] == higher_period)
            first_start = scheduled[active['at']]
            if (not applied['given_approval_used'] or aligned not in slots or active['at'] != slots[aligned]
                    or first_start < applied['last_confirmed_at']):
                raise ValueError('HOLDING23_UPPER_BAR_STRADDLES_HANDOVER')
            conditional['first_full_upper'] = dict(start=first_start, end=active['at'])
            first_given = conditional
            break
        output[frequency] = dict(first_checked=examined, base=first_base, earlier_aligned_blocked=first_blocked,
                                 if_independently_approved=first_given, owner_approved=False)
    return output


def replay():
    raw_s2 = read(ROOT / 'output/subing-original-owner-review' / (rule.S2_SHA256 + '.txt'), rule.S2_SHA256)
    if raw_s2.decode() != '减1手，清仓，减1手':
        raise ValueError('HOLDING23_S2_EVIDENCE')
    data, points = _load()
    boxes, bottoms = _structure_cases(data, points)
    sources = dict(geometry_frozen_sha256=STRUCTURE_SHA, market_sha256=data[-1], s2_answer_sha256=rule.S2_SHA256,
                   replay_sha256=sha256(Path(__file__).read_bytes()).hexdigest(),
                   holding_sha256=sha256(Path(rule.__file__).read_bytes()).hexdigest(),
                   structural_sha256=sha256(Path(geometry.short.__file__).read_bytes()).hexdigest(),
                   holding17_inputs_sha256=sha256(Path(archive.__file__).read_bytes()).hexdigest())
    return _wire(dict(scope=SCOPE, sources=sources, days=len(data[1]), minutes=len(data[0]),
                      autonomous_entries=0, independent_score=None,
                      box_cases=boxes, bottom_cases=bottoms,
                      box_status_counts=Counter(case['result']['status'] for case in boxes),
                      bottom_status_counts=Counter(case['result']['status'] for case in bottoms),
                      handover=_handover_cases(data)))


if __name__ == '__main__':
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, allow_nan=False))
