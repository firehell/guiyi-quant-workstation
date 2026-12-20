"""Opened JM2605 range diagnostics and unchanged P14/T6 regression."""
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_original_holding29 as holding
from scripts.research import subing_original_intraday28 as intraday28
from scripts.research import subing_original_intraday29 as intraday
from scripts.research import subing_original_risk29 as prior

UNANSWERED = ("P17", "P18", "A32", "B19")
P17_DAY = date(2026, 1, 23)
P18_CLOCKS = (
    datetime.fromisoformat("2025-12-24T10:00:00+08:00"),
    datetime.fromisoformat("2025-12-22T11:30:00+08:00"),
)
LOSS_ORIGIN = datetime.fromisoformat("2026-01-13T21:30:00+08:00")
CONTRACT = holding.CONTRACT


def _crosses(warm, factors):
    for frequency, rows in factors.items():
        previous = (warm[frequency][-1].dif, warm[frequency][-1].dea)
        for at, row in rows.items():
            point = cross_point(previous, row["dif"], row["dea"])
            if point.cross in ("GOLDEN", "DEATH"):
                yield frequency, at, point
            previous = row["dif"], row["dea"]


def _close_point(bar, frequency, factors, sources):
    if frequency == "1m":
        source = bar.source_identity
    else:
        frame = factors[frequency][bar.bar_end]
        if (frame["trading_day"] != str(bar.trading_day)
                or Decimal(frame["close"]) != bar.close):
            raise ValueError("RISK30_VERIFIED_AGGREGATE_MISMATCH")
        source = payload_hash((sources[frequency + ".json"], frame, bar.source_identity))
    return dict(at=bar.bar_end, close=bar.close, source=source, frequency=frequency)


def diagnose(data):
    minutes, clocks, warm, factors, sources = data
    by_day, cross_by_day = defaultdict(list), defaultdict(list)
    for row in minutes:
        by_day[row.execution.bar.trading_day].append(row)
    minute_index = {row.execution.bar.bar_end: row.execution.bar for row in minutes}
    for frequency, at, point in _crosses(warm, factors):
        cross_by_day[minute_index[at].trading_day].append((frequency, at, point))
    if (len(minutes), len(clocks)) != (14715, 43) or set(by_day) != set(clocks):
        raise ValueError("RISK30_OPENED_WINDOW")

    cases, examples, frequencies = [], {}, ("1m", *factors)
    by_frequency = {freq: Counter() for freq in frequencies}
    for schedule in holding.old._calendar(clocks):
        sessions = schedule.sessions
        day = sessions[0].trading_day
        rows = by_day[day]
        assessment = intraday28._range(sessions, rows)
        range_known_at = rows[14].received_at
        firsts = {}
        for frequency in frequencies:
            ends = clocks[day]["15m"].minute_ends if frequency == "1m" else clocks[day][frequency].management_ends
            firsts[frequency] = next((
                dict(**_close_point(minute_index[at], frequency, factors, sources),
                     side="ABOVE" if minute_index[at].close > assessment.upper else "BELOW")
                for at in ends if at > range_known_at
                and intraday.close_left_range(minute_index[at].close, assessment.lower, assessment.upper)
            ), None)
        one = firsts["1m"]
        if (one["at"].isoformat() if one else None) != assessment.first_close_exit:
            raise ValueError("RISK30_1M_ARCHIVE_PARITY")
        case = dict(day=day, opened_at=sessions[0].start, range_known_at=range_known_at, lower=assessment.lower,
                    upper=assessment.upper, first_close=firsts, raw_crosses=[])
        cases.append(case)
        for frequency, point in firsts.items():
            counts = by_frequency[frequency]
            counts["days_with_break"] += point is not None
            counts["different_first_vs_1m"] += (point["at"] if point else None) != (one["at"] if one else None)
            counts["no_break_despite_1m"] += one is not None and point is None
            counts["opposite_first_direction_vs_1m"] += (
                one is not None and point is not None and one["side"] != point["side"]
            )
        minutes_from_range = {row.execution.bar.bar_end: count for count, row in enumerate(rows[15:], 1)}
        for frequency, at, point in sorted(cross_by_day[day], key=lambda item: (item[1], item[0])):
            if at <= range_known_at:
                continue
            reference, current = firsts["1m"], firsts[frequency]
            known_on_1m = reference is not None and reference["at"] <= at
            known_on_signal_period = current is not None and current["at"] <= at
            counts = by_frequency[frequency]
            counts["raw_crosses_after_range"] += 1
            counts["one_minute_already_out_signal_clock_waits"] += known_on_1m and not known_on_signal_period
            bar = minute_index[at]
            item = dict(**_close_point(bar, frequency, factors, sources), cross=point.cross,
                        height=Decimal(str(point.height)), first_1m_break_known=known_on_1m,
                        first_same_frequency_break_known=known_on_signal_period)
            case["raw_crosses"].append(item)
            if frequency == "15m" and at in P18_CLOCKS:
                if known_on_1m:
                    raise ValueError("RISK30_P18_ALREADY_LEFT_RANGE")
                examples[at] = dict(**item, day=day, lower=assessment.lower, upper=assessment.upper,
                                    range_known_at=range_known_at, completed_trading_minutes=minutes_from_range[at],
                                    elapsed_clock_minutes=int((at-range_known_at) / intraday28.MINUTE),
                                    completed_signal_bars=sum(range_known_at < end <= at
                                                              for end in clocks[day][frequency].management_ends))
    if set(examples) != set(P18_CLOCKS):
        raise ValueError("RISK30_P18_CHART_SCOPE")
    result = dict(frequencies=frequencies, stats=by_frequency, cases=cases,
                  p17_example=next(case for case in cases if case["day"] == P17_DAY),
                  p18_examples=[examples[at] for at in P18_CLOCKS])
    return dict(result, approved_close_frequency=None, approved_inside_duration=None,
                decision=None, autonomous_entries=0)


def _loss_example(data, t6):
    row, = (item for item in t6["records"] if item["origin"] == LOSS_ORIGIN
            and item["opening_frequency"] == "30m")
    point, = row["counted"]
    if Decimal(point["remaining_gross"]) >= 0 or row["receipt"] is not None or point["count"] != 1:
        raise ValueError("RISK30_T6_LOSS_DRIFT")
    scenario = holding.old.Scenario("30m", LOSS_ORIGIN, None, ("RISK30_GIVEN_T6_LOSS_CASE",))
    study = holding.Study(data, scenario, "risk30-t6-loss-readback")
    study.run()
    holding.old._reconciled(study)
    if ([item["at"] for item in study.transfers if item["frequency"] == "60m"] != [row["transfer"]["at"]]
            or study.finish != "FLAT_AFTER_EXECUTION"):
        raise ValueError("RISK30_T6_LOSS_ACCOUNT_PATH")
    fill = study.account.fills[-1]
    established = next((item["exit"] for item in study.trace if item["exit"] is not None
                        and item["exit"]["intent_id"] == fill.decision_id), None)
    if established is None or fill.fill_at <= established["confirmed_at"]:
        raise ValueError("RISK30_T6_LOSS_EXIT_PROOF")
    return dict(origin=LOSS_ORIGIN, given=True, transfer_at=row["transfer"]["at"], first_complete=point,
                t6_decision=None, natural_managing_exit=asdict(fill), existing_obligation=established)


def replay():
    from scripts.research import subing_original_owner30 as owner

    intake = owner.report()
    if set(UNANSWERED).intersection(intake["answers"]):
        raise ValueError("RISK30_UNANSWERED_SCOPE")
    digest29, _ = prior.owner_answers()
    data, points = holding.old.previous._load()
    p14 = prior._p14(data, holding.Study, digest29)
    t6 = prior._t6(data, points, holding.Study, digest29)
    return _wire(dict(answers_sha256=intake["sources"]["14"], unanswered=UNANSWERED,
                      market_sha256=data[-1], range_review=diagnose(data),
                      p14=p14, t6=t6, t6_loss_example=_loss_example(data, t6),
                      independent_score=None))


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, indent=2))
