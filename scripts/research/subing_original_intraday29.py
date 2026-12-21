"""Replay the confirmed opening range and volume-weighted line on opened JM2605 data."""
from collections import Counter
from dataclasses import dataclass, replace
from decimal import Decimal as D
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire
from guiyi_quant import subing_original_risk29 as rules
from scripts.research import subing_original_intraday28 as prior
from scripts.research.subing_original_risk29 import owner_answers


@dataclass(frozen=True, slots=True)
class Turnover:
    total: D = D(0)
    accepted_weight: D = D(0)
    excluded_minutes: int = 0
    excluded_weight: D = D(0)

    def observe(self, *, low: D, high: D, amount: D, volume: D, multiplier: D) -> tuple["Turnover", bool]:
        if (any(type(value) is not D or not value.is_finite() for value in (low, high, volume, multiplier))
                or not D(0) < low <= high or multiplier <= 0 or volume < 0):
            raise ValueError("INTRADAY29_WEIGHT_OR_PRICE")
        weight = volume * multiplier
        if type(amount) is not D or not amount.is_finite() or not low * weight <= amount <= high * weight:
            return replace(self, excluded_minutes=self.excluded_minutes + 1,
                           excluded_weight=self.excluded_weight + weight), False
        return replace(self, total=self.total + amount, accepted_weight=self.accepted_weight + weight), True

    @property
    def valid_only_average(self):
        return self.total / self.accepted_weight if self.accepted_weight else None

    @property
    def verified_average(self):
        return None if self.excluded_minutes else self.valid_only_average


def close_left_range(close: D, lower: D, upper: D) -> bool:
    if (any(type(value) is not D or not value.is_finite() for value in (close, lower, upper))
            or not D(0) < lower <= upper or close <= 0):
        raise ValueError("INTRADAY29_CLOSE_RANGE")
    return close < lower or close > upper


def report():
    digest, answers = owner_answers()
    days, _, by_day, calendar, _, sources = prior.archive._prepared()
    raw = prior.prior.DEST.read_bytes()
    if sha256(raw).hexdigest() != prior.prior.IDENTITY:
        raise ValueError("INTRADAY29_TURNOVER_IDENTITY")
    cases, excluded, counts, example = [], [], Counter(), None
    for day, schedule, source in zip(days, calendar, json.loads(raw), strict=True):
        if str(day) != source["day"] or day != schedule.sessions[0].trading_day:
            raise ValueError("INTRADAY29_DAY")
        rows = by_day[day]
        assessment = prior._range(schedule.sessions, rows)
        first_close_end = None
        totals = Turnover()
        counts["days"] += 1
        for index, (row, amount) in enumerate(zip(rows, map(D, source["amounts"]), strict=True)):
            bar, facts = row.execution.bar, row.execution.facts
            if index >= 15 and first_close_end is None and close_left_range(bar.close, assessment.lower, assessment.upper):
                first_close_end = bar.bar_end.isoformat()
            totals, accepted = totals.observe(low=bar.low, high=bar.high, amount=amount, volume=bar.volume,
                                              multiplier=facts.multiplier)
            average = totals.verified_average
            counts["minutes"] += 1
            counts["verified_average_minutes"] += average is not None
            if not accepted:
                excluded.append(dict(at=bar.bar_end, trading_day=day, source=bar.source_identity,
                                     excluded_weight=totals.excluded_weight,
                                     valid_only_average=totals.valid_only_average, verified_average=average))
            if str(day) == "2025-12-10" and bar.bar_end.astimezone(rules.LOCAL).strftime("%H:%M") == "13:40":
                example = dict(at=bar.bar_end, close=bar.close, source=bar.source_identity,
                               verified_average=average, close_ge_1pc_above=average is not None and
                               bar.close >= average * prior.UP)
        if first_close_end != assessment.first_close_exit:
            raise ValueError("INTRADAY29_ARCHIVED_CLOSE_PARITY")
        counts["days_with_close_break"] += first_close_end is not None
        counts["first_wick_differs"] += first_close_end != assessment.first_ohlc_exit
        cases.append(dict(day=day, start=schedule.sessions[0].start, lower=assessment.lower,
                          upper=assessment.upper, first_close_end=first_close_end,
                          first_wick_reference=assessment.first_ohlc_exit, session_count=len(schedule.sessions),
                          range_known_at=schedule.sessions[0].start + 15 * prior.MINUTE,
                          excluded_minutes=totals.excluded_minutes, excluded_weight=totals.excluded_weight,
                          verified_average=totals.verified_average, valid_only_average=totals.valid_only_average))
    if example is None:
        raise ValueError("INTRADAY29_REVIEW_EXAMPLE_MISSING")
    return _wire(dict(version=rules.VERSION, answer_sha256=digest, answers={k: answers[k] for k in ("P15", "P16")},
                      anchor="FIRST_VERIFIED_SESSION_OF_TRADING_DAY", turnover_source=prior.prior.IDENTITY,
                      vwap_definition="sum(turnover) / (contract_multiplier * sum(volume))",
                      sources=sources, diagnostic_close_frequency="1m", operational_close_frequency=None,
                      observation_duration=None, counts=counts, cases=cases, excluded=excluded,
                      example=example, action=None))


if __name__ == "__main__":
    print(json.dumps(report(), ensure_ascii=False, indent=2, sort_keys=True))
