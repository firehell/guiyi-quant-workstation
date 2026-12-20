"""Cross-check reviewed exits, timed protection and P7 on opened JM2605 data."""

from dataclasses import asdict
from datetime import datetime
from decimal import Decimal as D
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_holding31 as b19
from guiyi_quant import subing_original_risk23 as p7
from guiyi_quant import subing_original_risk28 as p11
from guiyi_quant import subing_original_risk29 as timing
from guiyi_quant.subing_original.account import SubmitExit
from guiyi_quant.subing_original.decision import DecisionFrame, apply_account_protection
from scripts.research import subing_original_daily27 as marks
from scripts.research import subing_original_daily28 as daily
from scripts.research import subing_original_holding29 as holding
from scripts.research import subing_original_risk27 as ledger
from scripts.research import subing_original_risk30 as handover

CONTRACT, TICK = ledger.CONTRACT, ledger.TICK
RUN = "discipline32:opened-jm2605:conditional-long"
LOSS_CLOSE = datetime.fromisoformat("2026-01-14T11:30:00+08:00")
P14_CASE = datetime.fromisoformat("2026-01-22T14:50:00+08:00")


def _commands(book):
    return tuple(ledger.record(item) for item in book.tape)


class ReviewedLongReplay(ledger.LongReplay):
    """Use the original conditional entry journal and replace strict EMA exits with B19."""
    def __init__(self, prepared):
        super().__init__(prepared, reverse_management=True)
        self.account = ledger.account.Account(RUN, self.account.policy, calendar=self.calendar)
        self.minute_index = {minute.execution.bar.bar_end: minute for minute in self.minutes}
        self.b19 = []

    def _manage(self, minute, frequency, at):
        book = self.account
        previous, current = self.market[at][frequency]
        bar = ledger.longs.training.blind.technical_observation(
            tuple({**row, "ema21": row["ema"]} for row in (previous, current)), frequency,
            minute.received_at + TICK,
        )
        if not b19.strict_ema_breach("LONG", bar) or not book.expects_management_close(CONTRACT):
            return super()._manage(minute, frequency, at)
        physical = minute.execution.bar
        state = self.state
        if ((frequency, at) not in self.verified or bar.bar_end != at or bar.close != physical.close
                or book.management_period(CONTRACT) != state.period):
            raise ValueError("DISCIPLINE32_LONG_B19_CLOCK")
        position = book.positions[CONTRACT]
        source = payload_hash((frequency, current, physical.source_identity))
        book.apply(ledger.account.ManagementClose(position.position_id, CONTRACT, frequency, at, bar.confirmed_at,
                                                   bar.close, source))
        pending = book.pending_exits.get(CONTRACT)
        if pending is not None and pending != state.exit_state.pending:
            self.state = apply_account_protection(state, pending)
            self.b19.append(dict(at=at, provided_close=bar.close, ema21=bar.ema21, status="EARLIER_ACCOUNT_CLEAR",
                                 obligation=asdict(pending)))
            return
        cross = None
        if bar.raw_macd_cross:
            cross = b19.longs.old.GoldenCross(CONTRACT, frequency, at, bar.confirmed_at, bar.previous_bar_end,
                                             previous["dif"], previous["dea"], current["dif"], current["dea"], source)
        started = max(bar.previous_bar_end, physical.session_open_at) if frequency == "30m" else None
        step = b19.advance_jm_research(
            state, DecisionFrame(bar.confirmed_at, exit=bar), previous_close=D(previous["close"]),
            structure_point=self.structures[frequency, at], active_bar_started_at=started, adverse_macd=cross,
            previous_confirmed_at=self.minute_index[bar.previous_bar_end].received_at + TICK,
        ).decision
        if step.status != "EXIT_INTENT" or b19.B19 not in step.exit.reasons or step.exit.quantity != position.quantity:
            raise ValueError("DISCIPLINE32_LONG_B19_OBLIGATION")
        book.apply(SubmitExit(step.exit))
        self.state = step.state
        self.b19.append(dict(at=at, provided_close=bar.close, ema21=bar.ema21, status=step.status,
                             obligation=asdict(step.exit)))


def _inspect_recovery(run):
    """Inspect and restore exact account state around each historical recovery command."""
    base = run.account
    book = ledger.account.Account(base.run_id, base.policy, calendar=base.calendar)
    records, reports, pauses = [], [], []
    for command in base.tape:
        raw = ledger.record(command)
        before = dict(book.risk.halted_products)
        if isinstance(command, p7.ReviewOpportunity):
            evidence = command.evidence
            product = book.marks[evidence.contract].execution.bar.product
            prior_day = before[product]
            prior_loss = [item for item in book.closed_rounds if item.closed_at < evidence.known_at][-3:]
            prefix = ledger.restore(book.run_id, book.policy, records, calendar=book.calendar)
            if (ledger.projection(prefix) != ledger.projection(book) or book.positions or book.pending_exits
                    or book.pending_opens or book.day_halted or book.clear_pending or len(prior_loss) != 3
                    or any(item.contract != evidence.contract or item.gross >= item.fees for item in prior_loss)
                    or not evidence.independently_qualified or not prior_day < evidence.day):
                raise ValueError("DISCIPLINE32_RECOVERY_PREFIX")
            book.apply(command)
            after_review = ledger.projection(book)
            prefix.apply(command)
            prefix.apply(command)
            if (ledger.projection(prefix) != after_review or ledger.projection(book) != after_review
                    or book.pending_opens or book.pending_exits or book.positions
                    or product in dict(book.risk.halted_products)):
                raise ValueError("DISCIPLINE32_RECOVERY_IS_NOT_OPENING")
            reports.append(dict(at=evidence.known_at, source=evidence.source_identity, paused_on=prior_day,
                                member_rounds=[asdict(item) for item in prior_loss], review_placed_order=False,
                                prefix_sha256=payload_hash(records)))
        else:
            book.apply(command)
        after = dict(book.risk.halted_products)
        if set(after) - set(before):
            settled = book.closed_rounds[-1]
            pauses.append(dict(at=settled.closed_at, trade_date=settled.trading_day, round_id=settled.round_id,
                               round_net=settled.gross - settled.fees, held=bool(book.positions)))
        records.append(raw)
    if (ledger.projection(book) != ledger.projection(base) or _commands(book) != _commands(base)
            or [item["at"] for item in pauses] != [item["at"] for item in run.pauses]):
        raise ValueError("DISCIPLINE32_P7_REPLAY_DRIFT")
    return pauses, reports


def _long():
    prepared = ledger.longs._prepared()
    baseline = ledger.LongReplay(prepared, reverse_management=True).drive()
    run = ReviewedLongReplay(prepared).drive()
    book = run.account
    if (ledger._fill_values(book) != ledger._fill_values(baseline.account)
            or len(book.closed_rounds) != len(baseline.account.closed_rounds)
            or book.day_loss_triggers != baseline.account.day_loss_triggers):
        raise ValueError("DISCIPLINE32_B19_BASELINE_EXECUTION_DRIFT")
    pauses, reviews = _inspect_recovery(run)
    ids = {row["obligation"]["intent_id"] for row in run.b19 if row["status"] == "EXIT_INTENT"}
    fills = [fill for fill in book.fills if fill.decision_id in ids]
    exits = {row["obligation"]["intent_id"]: row["obligation"] for row in run.b19}
    if (not ids or set(ids) != {fill.decision_id for fill in fills} or
            any(fill.fill_at <= exits[fill.decision_id]["confirmed_at"] for fill in fills)):
        raise ValueError("DISCIPLINE32_B19_FILLS")
    return dict(scope="ARCHIVED_CONDITIONAL_ENTRY_PLUS_B19_P9_P7", market_sha256=prepared[1],
                fills=len(book.fills), completed_rounds=len(book.closed_rounds), unchanged_economics=True,
                b19_reviews=run.b19, b19_fills=[asdict(fill) for fill in fills], stop_events=pauses,
                recovery_reviews=reviews, account_day_loss_triggers=book.day_loss_triggers,
                original_commands_sha256=payload_hash(_commands(baseline.account)),
                revised_commands_sha256=payload_hash(_commands(book)))


class LosingHandoverReplay(holding.Study):
    """On the first proven post-handover hour, decide with B19 and the T6 clock."""
    def __init__(self, data, scenario, lane):
        super().__init__(data, scenario, lane)
        self.same_close = None

    def _evaluate(self, minute):
        at = minute.execution.bar.bar_end
        if at != LOSS_CLOSE:
            return super()._evaluate(minute)
        cursor = self.cursor
        frame_period = self.account.management_period(CONTRACT)
        clock = self.engine.clock
        frequency = frame_period.active_frequency
        if (frequency != "60m" or frame_period.handover_evidence_id is None
                or self.engine.frequency != frequency or at not in clock.management_ends
                or cursor.first_upper is None or cursor.first_upper.end != at):
            raise ValueError("DISCIPLINE32_FIRST_FULL_MANAGER")
        start, end = next((start, end) for start, end in clock.sessions if start < at <= end)
        if not timing.full_hour_after_handover(bar_end=at, session_open=start, session_close=end,
                                                handover_at=frame_period.active_since):
            raise ValueError("DISCIPLINE32_T6_FULL_BUCKET")
        prev_at = self.predecessors[frequency][at]
        bars = self.factors[frequency]
        compared = holding.old.previous._frame(cursor, None, minute, self.index[prev_at], bars[at], bars[prev_at])
        source = payload_hash((self.sources[frequency + ".json"], bars[at], minute.execution.bar.source_identity))
        book = self.account
        position = book.positions[CONTRACT]
        if not book.expects_management_close(CONTRACT):
            raise ValueError("DISCIPLINE32_T6_MANAGER_CLOCK")
        book.apply(ledger.account.ManagementClose(position.position_id, CONTRACT, frequency, at,
                                                   compared.bar.confirmed_at, compared.bar.close, source))
        gross, _ = marks._gross_net(book, position, minute)
        t6 = timing.handover_duration_reason(completed_hours=1, remaining_gross=gross)
        if book.pending_exits or t6 is not None or gross >= 0:
            raise ValueError("DISCIPLINE32_T6_FIRST_LOSS_PRIORITY")
        geometry = holding.old.previous._gold(compared, bars[at], bars[prev_at])
        adverse = geometry if b19.shorts.prior.cross_point((geometry.previous_dif, geometry.previous_dea),
                                                            geometry.dif, geometry.dea).cross == "GOLDEN" else None
        step = b19.advance_short(cursor, compared, adverse_macd=adverse)
        if (step.status != "EXIT_INTENT" or b19.B19 not in step.exit.reasons
                or step.exit.quantity != position.quantity):
            raise ValueError("DISCIPLINE32_FIRST_FULL_B19")
        book.apply(SubmitExit(step.exit))
        self.transfers[-1]["observed"] = at
        self.cursor = step.state
        self.engine.position = step.state.position
        self.engine.state = step.state.position.decision
        self.same_close = dict(at=at, completed_hours=1, gross_remaining=gross, t6=t6,
                               actual_manager=frequency, transfer=frame_period.handover_evidence_id,
                               close=compared.bar.close, ema21=compared.bar.ema21, obligation=asdict(step.exit))


def _time(data):
    scenario = holding.old.Scenario("30m", handover.LOSS_ORIGIN, None, ("DISCIPLINE32_GIVEN_T6_LOSS",))
    run = LosingHandoverReplay(data, scenario, "discipline32-b19-t6")
    run.run()
    holding.old._reconciled(run)
    receipt = next(fill for fill in run.account.fills if fill.decision_id == run.same_close["obligation"]["intent_id"])
    if run.finish != "FLAT_AFTER_EXECUTION" or not receipt.fill_at > run.same_close["at"]:
        raise ValueError("DISCIPLINE32_T6_B19_RECEIPT")
    terminal = ledger.restore(run.account.run_id, run.account.policy, _commands(run.account), calendar=run.calendar)
    if ledger.projection(terminal) != ledger.projection(run.account):
        raise ValueError("DISCIPLINE32_T6_B19_RESTART")

    # Review only the given 30m history that supplied the confirmed 14:50 example.
    date = P14_CASE.date()
    clocks = data[1][date]
    clock = clocks["30m"]
    tail = holding.Study(data, holding.old.Scenario("30m", clock.management_ends[0], None, ("DISCIPLINE32_GIVEN_P14",)),
                         "discipline32-p14")
    tail.run(tuple(minute for minute in tail.minutes if minute.execution.bar.bar_end <= P14_CASE))
    digest, _ = handover.prior.owner_answers()
    row = handover.prior._tail_row(tail, P14_CASE, clock.minute_ends[-1], "30m", digest)
    if row["receipt"]["remaining"] or row["receipt"]["status"] != "SETTLED":
        raise ValueError("DISCIPLINE32_P14_RECEIPT")

    p11_case = handover.prior.prior._january22(data, handover.prior.prior.P9Study, ledger)
    if (p11_case["receipt"]["remaining"] or p11_case["earlier_exit"]["action"] != "REDUCE"
            or p11_case["receipt"]["obligation"]["reasons"] != (p11.SIXTY_REASON,)):
        raise ValueError("DISCIPLINE32_P11_PRIORITY")
    daily_report = daily.replay()
    eligible_daily = [case for case in daily_report["cases"] if case["status"] == "THREE_DAYS_AUDITABLE"]
    if len(eligible_daily) != 16 or daily_report["settled"] != 10:
        raise ValueError("DISCIPLINE32_P11_DAILY")
    return dict(b19_at_first_t6_hour=dict(**run.same_close, fill=asdict(receipt), given=True,
                                         journal_sha256=payload_hash(_commands(run.account))),
                p14=row, p11=p11_case,
                daily_p11=dict(days=daily_report["verified_daily"], checked_third_day=len(eligible_daily),
                               settled=daily_report["settled"], market_sha256=daily_report["sources"]))


def replay():
    data = holding.old.previous.archive._archive()
    conditional = _long()
    timed = _time(data)
    return _wire(dict(scope="OPENED_JM2605_DISCIPLINE_REVIEW_ONLY", conditional_long=conditional, timing=timed,
                      market_sha256=data[-1], account_day_loss_observed=bool(conditional["account_day_loss_triggers"]),
                      autonomous_entries=0, independent_score=None,
                      r5="CONFIRMED_HOLD_AND_STOP_RECOVERY_EVIDENCE_OPENING_RANGE_PORTION_PENDING"))


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, allow_nan=False))
