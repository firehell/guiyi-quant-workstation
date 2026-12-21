"""P14 and T6 on the opened JM2605 physical minute archive."""
from collections import Counter
from dataclasses import asdict
from datetime import date, datetime
import json

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_risk27 as p9
from guiyi_quant import subing_original_risk29 as rules
from guiyi_quant.subing_original.account import MinuteBatch
from guiyi_quant.subing_original.exits import ExitObligation
from scripts.research import subing_original_daily27 as daily
from scripts.research import subing_original_holding28 as holding
from scripts.research import subing_original_risk28 as prior

CONTRACT = holding.CONTRACT
P14_DATE = date(2026, 1, 22)
PROBE_ORIGIN = datetime.fromisoformat("2025-12-08T21:15:00+08:00")
EXPECTED = {
    "P14": "14:50",
    "T6": "接手后首根完整 60 分钟线算第一根",
    "P15": "收盘越界才算",
    "P16": "成交均价，按成交量加权",
}


def owner_answers():
    from scripts.research import subing_original_owner29 as owner

    report = owner.report()
    subset = {key: report["answers"][key] for key in EXPECTED}
    # The questionnaire typography may omit the spaces around the frequency.
    if any("".join(subset[key].split()) != "".join(value.split()) for key, value in EXPECTED.items()):
        raise ValueError("RISK29_REVIEW_ANSWERS")
    return report["sources"]["13"], subset


def _tail_row(study, at, day_close, initial_frequency, digest):
    book, cursor = study.account, study.cursor
    unresolved = bool(book.positions and cursor and (
        cursor.unresolved_high_protection or cursor.unresolved_structure or not cursor.high_prefix
    ))
    row, _ = prior.close.old.rule.assess(book, end=at, day_close=day_close, unresolved=unresolved, given_short=True)
    pending = book.pending_exits.get(CONTRACT)
    row.update(initial_frequency=initial_frequency, active_frequency=study.engine.frequency,
               eligible_current_period=study.engine.frequency in ("15m", "30m"),
               prior_exit=asdict(pending) if pending else None, superseded_exit=None, receipt=None, given=True)
    pending_reduce_at_loss = pending is not None and pending.action == "REDUCE" and row["gross"] < 0
    if row["status"] != "LOSS" and not pending_reduce_at_loss:
        return row
    mark = book.marks[CONTRACT].execution.bar
    reason = rules.tail_reason(study.engine.frequency, observed_at=at, final_session_open=mark.session_open_at,
                               day_close=day_close, remaining_gross=row["gross"])
    if reason:
        position = book.positions[CONTRACT]
        intent = rules.clear_obligation(position_id=position.position_id, contract=CONTRACT,
                                        quantity=position.quantity, bar_end=at, reason=reason,
                                        evidence_ids=(digest, mark.source_identity))
        suffix = tuple(study.index[at + index * prior.MINUTE]
                       for index in range(1, (day_close - at) // prior.MINUTE + 1))
        if any(not minute.active_rank1 or minute.execution.bar.session_close_at != day_close
               or minute.execution.bar.trading_day != mark.trading_day
               or minute.execution.bar.physical_contract != CONTRACT for minute in suffix):
            raise ValueError("RISK29_P14_EXECUTION_SESSION")
        row["receipt"] = prior._receipt(book, intent, suffix, holding.ledger)
        row["superseded_exit"] = pending.intent_id if pending_reduce_at_loss else None
    else:
        row["status"] = "CURRENT_PERIOD_OUTSIDE_P14"
    return row


def _p14(data, study_type, digest):
    _, clocks, _, _, _ = data
    rows, missing = [], []
    for day, frequencies in sorted(clocks.items()):
        for frequency in ("15m", "30m"):
            clock = frequencies[frequency]
            end = clock.minute_ends[-1]
            check_at = datetime.combine(day, rules.TAIL_CLOCK, rules.LOCAL)
            if check_at not in clock.minute_ends:
                missing.append((day, frequency))
                continue
            scenario = holding.old.Scenario(frequency, clock.management_ends[0], None, ("CLOSE19_FIRST_COMPLETION",))
            study = study_type(data, scenario, "risk29-p14")
            for at in clock.minute_ends:
                if at > check_at:
                    raise ValueError("RISK29_P14_SKIPPED_CHECK")
                minute = study.index[at]
                if study.finish is None:
                    study.step(minute)
                else:
                    study.account.apply(MinuteBatch((minute,)))
                if at == check_at:
                    rows.append(_tail_row(study, at, end, frequency, digest))
                    break
    example = next(row for row in rows if row["day"] == P14_DATE and row["initial_frequency"] == "30m")
    return dict(confirmed_clock="14:50 Asia/Shanghai", given_entries=len(rows), missing_clock=missing,
                statuses=Counter(row["status"] for row in rows),
                clear_queued=sum(row["receipt"] is not None for row in rows),
                settled=sum(row["receipt"] is not None and row["receipt"]["status"] == "SETTLED" for row in rows),
                january22=example, rows=rows, autonomous_entries=0)


def _t6_path(data, scenario, study_type, digest, lane):
    study = study_type(data, scenario, lane)
    counted, skipped = [], []
    transfer_id = None
    receipt = None
    execution_probe = None
    for index, minute in enumerate(study.minutes):
        study.step(minute)
        book = study.account
        position = book.positions.get(CONTRACT)
        if position is not None:
            period = book.management_period(CONTRACT)
            if period.active_frequency == "60m" and period.handover_evidence_id is not None:
                transfer_id = period.handover_evidence_id
                at = minute.execution.bar.bar_end
                day = minute.execution.bar.trading_day
                clock = study.clocks[day]["60m"]
                if at in clock.management_ends and at > period.active_since:
                    start, end = next((start, end) for start, end in clock.sessions if start < at <= end)
                    full = rules.full_hour_after_handover(bar_end=at, session_open=start, session_close=end,
                                                         handover_at=period.active_since)
                    command = book.management_closes.get((position.position_id, at))
                    if not full:
                        skipped.append(dict(at=at, session_open=start, session_close=end,
                                            management_close=command is not None))
                    elif command is not None:
                        close, result, _ = command
                        if close.frequency != "60m":
                            raise ValueError("RISK29_T6_WRONG_MANAGER")
                        gross, _ = daily._gross_net(book, position, minute)
                        counted.append(dict(at=at, start=at-rules.HOUR, quantity=position.quantity,
                                            remaining_gross=gross, source_identity=close.source_identity,
                                            protection=result, count=len(counted) + 1))
                        existing = book.pending_exits.get(CONTRACT)
                        reason = rules.handover_duration_reason(completed_hours=len(counted), remaining_gross=gross)
                        if (scenario.entry_at == PROBE_ORIGIN and scenario.frequency == "15m"
                                and len(counted) == 6 and reason is None and existing is None):
                            # Test only the physical execution path with a given clear.
                            # The actual positive mark never triggers a T6 decision.
                            probe = ExitObligation(f"{position.position_id}:T6_EXECUTION_PROBE:{at.isoformat()}",
                                                   position.position_id, CONTRACT, "CLEAR", position.quantity,
                                                   position.quantity, close.confirmed_at,
                                                   ("T6_EXECUTION_PROBE_ONLY",), (close.source_identity,))
                            execution_probe = dict(triggered_by_t6=False, gross_at_six=gross,
                                                   receipt=prior._receipt(book, probe, study.minutes[index+1:],
                                                                         holding.ledger))
                        if reason and (existing is None or existing.action != "CLEAR"):
                            intent = rules.clear_obligation(
                                position_id=position.position_id, contract=CONTRACT, quantity=position.quantity,
                                bar_end=at, reason=reason, evidence_ids=(digest, transfer_id, close.source_identity),
                            )
                            receipt = prior._receipt(book, intent, study.minutes[index+1:], holding.ledger)
                            break
        if study.finish is not None:
            break
    transfers = [item for item in study.transfers if item["frequency"] == "60m"]
    if bool(transfers) != bool(transfer_id):
        raise ValueError("RISK29_T6_HANDOVER_ACCOUNT_PARITY")
    if not transfers:
        return None
    return dict(origin=scenario.entry_at, opening_frequency=scenario.frequency, given=True, transfer=transfers[0],
                transfer_id=transfer_id, counted=counted, excluded_60m_buckets=skipped,
                receipt=receipt, execution_probe=execution_probe, natural_outcome=study.finish)


def _t6(data, points, study_type, digest):
    _, clocks, _, _, _ = data
    origins = {(frequency, day_clocks[frequency].management_ends[0]): None
               for day_clocks in clocks.values() for frequency in ("15m", "30m")}
    origins.update({(frequency, at): points[frequency][at].box_break
                    for frequency, at in holding.old.STARTS if frequency in ("15m", "30m")})
    records = []
    for (frequency, at), box in origins.items():
        scenario = holding.old.Scenario(frequency, at, box, ("OPENED_JM2605_GIVEN_RISK29_T6",))
        row = _t6_path(data, scenario, study_type, digest, "risk29-t6")
        if row is not None:
            records.append(row)
    probes = [row["execution_probe"] for row in records if row["execution_probe"] is not None]
    if len(probes) != 1 or probes[0]["receipt"]["status"] != "SETTLED":
        raise ValueError("RISK29_T6_EXECUTION_PROBE")
    return dict(given_origins=len(origins), autonomous_entries=0, transfers=len(records),
                reached_six=sum(len(row["counted"]) >= 6 for row in records),
                full_clears=sum(row["receipt"] is not None for row in records),
                settled=sum(row["receipt"] is not None and row["receipt"]["status"] == "SETTLED" for row in records),
                records=records)


def replay():
    from scripts.research import subing_original_holding29 as current

    digest, answers = owner_answers()
    data, points = holding.old.previous._load()
    if len(data[0]) != 14715 or len(data[1]) != 43:
        raise ValueError("RISK29_OPENED_SCOPE")
    return _wire(dict(version=rules.VERSION, answer_sha256=digest, answers=answers,
                      market_sha256=data[-1], management_protection=p9.VERSION,
                      p14=_p14(data, current.Study, digest), t6=_t6(data, points, current.Study, digest),
                      research_base=current.__name__, independent_score=None))


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True))
