"""Opening range and diagnostic intraday averages, anchored once per trading day."""
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import timedelta
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_risk28 as rules
from guiyi_quant.subing_original_risk27 import opening_range
from scripts.research import subing_original_daily27 as archive
from scripts.research import subing_original_intraday27 as prior
from scripts.research.subing_original_close24 import old as prior_close
from scripts.research.subing_original_risk28 import ANSWER_SHA, answers

MINUTE = timedelta(minutes=1)
UP = D("1.01")


@dataclass(frozen=True, slots=True)
class RangeAssessment:
    lower: D
    upper: D
    first_ohlc_exit: str | None
    first_close_exit: str | None


def _range(sessions, minutes):
    start = sessions[0].start
    end = sessions[-1].end
    region = opening_range(sessions[0], minutes[:15], as_of=start + 15 * MINUTE)
    if region is None:
        raise ValueError("INTRADAY28_FIRST_15_MISSING")
    lower, upper = region
    wick, close = None, None
    expected = (session.start + MINUTE * index for session in sessions
                for index in range(1, (session.end - session.start) // MINUTE + 1))
    for index, (at, row) in enumerate(zip(expected, minutes, strict=True)):
        bar = row.execution.bar
        if (at != bar.bar_end or not row.active_rank1 or not bar.observation_eligible
                or not bar.bar_end <= bar.confirmed_at <= row.received_at <= end):
            raise ValueError("INTRADAY28_PHYSICAL_CLOCK")
        if index < 15:
            continue
        if wick is None and (bar.low < lower or bar.high > upper):
            wick = at.isoformat()
        if close is None and not lower <= bar.close <= upper:
            close = at.isoformat()
    return RangeAssessment(lower, upper, wick, close)


def report():
    owner = answers()["P13"]
    days, _, by_day, calendar, _, sources = archive._prepared()
    raw = prior.DEST.read_bytes()
    if sha256(raw).hexdigest() != prior.IDENTITY:
        raise ValueError("INTRADAY28_TURNOVER_IDENTITY")
    counts = Counter()
    cases, unavailable = [], []
    example = None
    for (day, schedule, source) in zip(days, calendar, json.loads(raw), strict=True):
        sessions = schedule.sessions
        rows = by_day[day]
        if str(day) != source["day"] or day != sessions[0].trading_day:
            raise ValueError("INTRADAY28_DAY")
        assessment = _range(sessions, rows)
        counts["days"] += 1
        counts["ohlc_inside_day_end"] += assessment.first_ohlc_exit is None
        counts["close_inside_day_end"] += assessment.first_close_exit is None
        counts["first_exit_timing_differs"] += assessment.first_ohlc_exit != assessment.first_close_exit
        cases.append(dict(day=day, start=sessions[0].start, session_count=len(sessions),
                          range_known_at=sessions[0].start + 15 * MINUTE,
                          schedule_identity=sessions[0].source_identity, **asdict(assessment)))
        pairs = tuple(zip(rows, map(D, source["amounts"]), strict=True))
        day_estimates = prior._period(pairs, reset=False)
        session_estimates = prior._period(pairs, reset=True)
        for row, daily, segment in zip(rows, day_estimates, session_estimates, strict=True):
            bar = row.execution.bar
            counts["minutes"] += 1
            if daily[1] is None:
                unavailable.append(bar.bar_end.isoformat())
            else:
                counts["day_close_mean_vs_turnover_ge_1pc"] += (bar.close >= daily[0] * UP) != (
                    bar.close >= daily[1] * UP)
                if segment[1] is not None:
                    counts["day_vs_reset_turnover_ge_1pc"] += (bar.close >= daily[1] * UP) != (
                        bar.close >= segment[1] * UP)
            wall = bar.bar_end.astimezone(prior_close.rule.LOCAL).strftime("%H:%M")
            if str(day) == "2025-12-10" and wall == "13:40":
                example = dict(at=bar.bar_end, close=bar.close, source_identity=bar.source_identity,
                               first15_lower=assessment.lower, first15_upper=assessment.upper,
                               day_close_mean=daily[0], day_turnover_average=daily[1],
                               reset_turnover_average_reference_only=segment[1],
                               day_turnover_ge_1pc=bar.close >= daily[1] * UP,
                               reset_turnover_ge_1pc_reference_only=bar.close >= segment[1] * UP)
    if example is None:
        raise ValueError("INTRADAY28_REVIEW_EXAMPLE_MISSING")
    return _wire(dict(version=rules.VERSION, answer_sha256=ANSWER_SHA, owner_p13=owner, sources=sources,
                      turnover_source=prior.IDENTITY, anchor="FIRST_VERIFIED_SESSION_OF_TRADING_DAY",
                      counts=counts, cases=cases, turnover_unavailable=unavailable, example=example,
                      average_definition=None, confirmed_break_predicate=None, action=None))


if __name__ == "__main__":
    print(json.dumps(report(), ensure_ascii=False, sort_keys=True, indent=2))
