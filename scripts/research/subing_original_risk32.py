"""Recompute opening discipline and original stop/recovery evidence on opened JM2605 inputs."""
from collections import Counter
from dataclasses import asdict
from decimal import Decimal
from hashlib import sha256
import json

from app.market_data.domain import BarFrequency, CanonicalBar, SeriesKind, SeriesQuery
from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk32 as rules
from scripts.research import subing_original_intraday28 as intraday
from scripts.research import subing_original_intraday29 as turnover
from scripts.research import subing_original_risk30 as risk30
from scripts.research import subing_original_risk31 as prior


def _verified_turnover(opening, rows, source):
    identity = opening.product, opening.contract, opening.trading_day
    request = SeriesQuery(SeriesKind.CONTRACT, opening.product, BarFrequency.M1,
                          rows[0].execution.bar.session_open_at, rows[-1].execution.bar.bar_end,
                          contract=opening.contract)
    archived_query = dict(series_kind=request.series_kind.value, symbol=request.symbol, contract=request.contract,
                          frequency=request.frequency.value, start=request.start.isoformat(), end=request.end.isoformat())
    if source["day"] != str(opening.trading_day) or payload_hash(archived_query) != source["query"]:
        raise ValueError("RISK32_TURNOVER_QUERY_IDENTITY")
    joined = tuple(zip(rows, map(Decimal, source["amounts"]), strict=True))
    records = []
    for row, amount in joined:
        bar = row.execution.bar
        if ((bar.product, bar.physical_contract, bar.trading_day) != identity or bar.frequency != "1m"
                or not row.active_rank1 or not bar.observation_eligible):
            raise ValueError("RISK32_TURNOVER_PHYSICAL_IDENTITY")
        records.append(CanonicalBar(bar.bar_end, bar.trading_day, bar.open, bar.high, bar.low, bar.close,
                                    bar.volume, amount, bar.open_interest).as_record())
    if payload_hash(tuple(records)) != source["physical"]:
        raise ValueError("RISK32_TURNOVER_PHYSICAL_DIGEST")
    return joined


class OpeningDisciplineReplay:
    """One causal market and cumulative VWAP prefix per opened trading day."""

    def __init__(self, data=None):
        self.work = prior.OpeningRangeReplay(data=data)
        self.data = self.work.data
        raw = intraday.prior.DEST.read_bytes()
        if sha256(raw).hexdigest() != intraday.prior.IDENTITY:
            raise ValueError("RISK32_TURNOVER_SOURCE_DRIFT")
        self._load_turnover(json.loads(raw))

    def _load_turnover(self, sources):
        self.vwap = {}
        for day, source in zip(self.work.openings, sources, strict=True):
            opening = self.work.openings[day]
            limits = opening.expected_15m
            totals, points, previous = turnover.Turnover(), [], None
            for row, amount in _verified_turnover(opening, self.work.by_day[day], source):
                bar, terms = row.execution.bar, row.execution.facts
                totals, _ = totals.observe(low=bar.low, high=bar.high, amount=amount, volume=bar.volume,
                                          multiplier=terms.multiplier)
                at = bar.bar_end
                if at in self.data[3]["15m"]:
                    begin = max(previous, bar.session_open_at) if previous is not None else bar.session_open_at
                    previous = at
                    if at in limits:
                        proof = payload_hash((source["physical"], bar.source_identity, asdict(totals)))
                        points.append(rules.VWAPClose(bar.physical_contract, day, at, row.received_at + prior.TICK,
                                                      totals.verified_average, proof, at - begin))
            if tuple(point.ended_at for point in points) != limits:
                raise ValueError("RISK32_VWAP_CLOCK_DRIFT")
            self.vwap[day] = tuple(points)

    def review(self, at, *, side, frequency):
        opening, closes, as_of = self.work._prefix(at)
        return rules.review_opening_discipline(opening, closes, self.vwap[opening.trading_day][:len(closes)],
                                               side=side, signal_frequency=frequency, signal_end=at, as_of=as_of)


def replay():
    market = OpeningDisciplineReplay()
    _, _, warm, frames, sources = market.data
    observations, counts = [], Counter()
    for frequency, at, point in risk30._crosses(warm, frames):
        side = "LONG" if point.cross == "GOLDEN" else "SHORT"
        outcome = market.review(at, side=side, frequency=frequency)
        counts[outcome.reason] += 1
        observations.append(dict(at=at, frequency=frequency, side=side, raw_cross_only=True,
                                 discipline=asdict(outcome)))
    examples = []
    for number, at in enumerate(risk30.P18_CLOCKS, 1):
        examples.append(dict(at=at, figure=number, owner="OPEN_LONG" if number == 1 else "WAIT",
                             research=asdict(market.review(at, side="LONG", frequency="15m"))))
    invalidations = []
    for opening in market.work.openings.values():
        previous = None
        for at in opening.expected_15m:
            current = market.review(at, side="LONG", frequency="15m")
            if (previous is not None and previous.reason == "VWAP_STRENGTH_RECHECK"
                    and current.reason == "STILL_IN_RANGE_WITHOUT_STRENGTH"):
                invalidations.append(dict(trading_day=opening.trading_day, at=at,
                                          previous=asdict(previous), current=asdict(current)))
            previous = current
    old = prior._opening_contrast(market.work)
    compared = []
    for row in old["candidates"]:
        outcome = market.review(row["at"], side="LONG", frequency="15m")
        base = "OPEN_LONG" if row["original_action"] == "RESEARCH_OPEN_QUEUED" else row["original_action"]
        compared.append(dict(at=row["at"], trading_day=row["trading_day"], original_action=row["original_action"],
                             discipline=asdict(outcome), research_entry=rules.qualify_entry(base, outcome)))

    return _wire(dict(policy=rules.POLICY, answer_sha256=market.work.answer_sha, sources=sources,
                      audited_days=len(market.work.openings), observations=observations, counts=counts,
                      p18_examples=examples, p18_label_used_in_rule=False, observed_invalidations=invalidations,
                      course_opening_probe=prior._course_opening_probe(market.work), old_ledger=old,
                      entry_contrast=compared, independent_score=None, intents=[]))


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, sort_keys=True, indent=2))
