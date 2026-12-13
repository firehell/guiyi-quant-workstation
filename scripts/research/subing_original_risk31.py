"""Apply P17/P18 to opened research admissions without changing the original ledger."""
from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import asdict
from datetime import datetime
from decimal import Decimal
from hashlib import sha256
import json

from app.market_data.research_inputs import _wire, payload_hash
from guiyi_quant import subing_original_risk31 as rules
from guiyi_quant.indicators.subing_macd import cross_point
from scripts.research import subing_original_holding17 as archive
from scripts.research import subing_original_holding24 as holding
from scripts.research import subing_original_intraday28 as intraday
from scripts.research import subing_original_intraday29 as turnover
from scripts.research import subing_original_risk27 as prior
from scripts.research import subing_original_risk30 as risk30

TICK = holding.TICK
ONE_PERCENT = Decimal("1.01")


class OpeningRangeReplay:
    """Causal market prefixes plus a separate review-availability clock."""

    def __init__(self, data=None, owner=None):
        if owner is None:
            from scripts.research import subing_original_owner31

            owner = subing_original_owner31.report()
        self.known = datetime.fromisoformat(owner["recorded_at"])
        self.answer_sha = owner["sources"]["15"]
        self.answers = {key: owner["answers"][key] for key in ("P17", "P18")}
        if ("".join(self.answers["P17"].split()), "".join(self.answers["P18"].split())) != (
                "15分钟", "图一开多，图二等"):
            raise ValueError("RISK31_OWNER_SCOPE")
        if data is None:
            data = archive._archive()
        if (len(data[1]), len(data[0])) != (43, 14715):
            raise ValueError("RISK31_OPENED_SCOPE")
        self._load_market(data)
        self.anchors = tuple(self._anchor(at, number) for number, at in enumerate(risk30.P18_CLOCKS, 1))

    def _load_market(self, data):
        self.data = data
        minutes, clocks, _, frames, sources = data
        self.index, by_day = {}, defaultdict(list)
        for row in minutes:
            bar = row.execution.bar
            self.index[bar.bar_end] = row
            by_day[bar.trading_day].append(row)
        self.by_day = by_day
        self.openings, self.closes = {}, {}
        for item in holding._calendar(clocks):
            sessions = item.sessions
            day = sessions[0].trading_day
            rows = by_day[day]
            assessment = intraday._range(sessions, rows)
            known = rows[14].received_at + TICK
            endpoints = tuple(at for at in clocks[day]["15m"].management_ends if at > rows[14].received_at)
            source = payload_hash((sessions[0].source_identity,
                                   tuple(row.execution.bar.source_identity for row in rows[:15])))
            self.openings[day] = rules.OpeningRange(
                "jm", item.contract, day, assessment.lower, assessment.upper, known, source, endpoints,
            )
            market = []
            for at in endpoints:
                row = self.index[at]
                bar = row.execution.bar
                close = frames["15m"][at]
                if close["trading_day"] != str(day) or Decimal(close["close"]) != bar.close:
                    raise ValueError("RISK31_15M_PHYSICAL_PARITY")
                source = payload_hash((sources["15m.json"], close, bar.source_identity))
                market.append(rules.RangeClose(item.contract, day, "15m", at, row.received_at + TICK,
                                               bar.close, source))
            self.closes[day] = tuple(market)

    def _prefix(self, at):
        row = self.index[at]
        day = row.execution.bar.trading_day
        opening = self.openings[day]
        now = row.received_at + TICK
        limit = bisect_left(opening.expected_15m, now)
        return opening, self.closes[day][:limit], now

    def _anchor(self, at, number):
        opening, closes, now = self._prefix(at)
        point = self.data[3]["15m"]
        endpoints = tuple(point)
        previous = point[endpoints[endpoints.index(at) - 1]]
        current = point[at]
        crossing = cross_point((previous["dif"], previous["dea"]), current["dif"], current["dea"])
        result = rules.review_opening_range(
            opening, closes, (), side="LONG", signal_frequency="15m", as_of=now, calibration_at=now,
        )
        expected_count = 11 if number == 1 else 16
        if crossing.cross != "GOLDEN" or result.reason != "P18_UNPROVEN" or result.completed_inside != expected_count:
            raise ValueError("RISK31_P18_SOURCE_DRIFT")
        return rules.RangeAnchor(f"P18_FIGURE_{number}", opening.product, opening.contract,
                                 "LONG", "15m", opening.trading_day,
                                 at, self.known, result.completed_inside, number == 1,
                                 payload_hash((self.answer_sha, opening.source, tuple(bar.source for bar in closes))))

    def review(self, at, *, side, frequency, historical=True, in_sample=False):
        if historical and in_sample:
            raise ValueError("RISK31_HISTORICAL_IN_SAMPLE")
        opening, closes, now = self._prefix(at)
        return rules.review_opening_range(
            opening, closes, self.anchors, side=side, signal_frequency=frequency, as_of=now,
            calibration_at=now if historical else self.known, include_target_day=in_sample,
            require_earlier_market_day=historical,
        )


def _opening_contrast(work):
    data = work.data
    prepared = prior.longs._prepared()
    if prepared[1] != data[-1]:
        raise ValueError("RISK31_ENTRY_ARCHIVE_IDENTITY")
    original = prior.LongReplay(prepared, reverse_management=True).drive()
    projection = prior.projection(original.account)
    rows = []
    for old in original.candidates:
        at = old["at"]
        base = "OPEN_LONG" if old["result"] == "RESEARCH_OPEN_QUEUED" else old["result"]
        history = work.review(at, side="LONG", frequency="15m")
        current = work.review(at, side="LONG", frequency="15m", historical=False)
        rows.append(dict(at=at, trading_day=old["day"], original_action=old["result"],
                         original_request=old.get("request_id"),
                         point_in_time=asdict(history), point_in_time_action=rules.qualify_entry(base, history),
                         current_review=asdict(current), current_review_action=rules.qualify_entry(base, current)))
    settled = tuple(original.account.closed_rounds)
    recovery_checks = [command for command in original.account.tape
                       if isinstance(command, prior.longs.p7.ReviewOpportunity)]
    checks = []
    for evidence, allowed in original.account.reviews.values():
        stopped = max(item["day"] for item in original.pauses if item["day"] < evidence.day)
        if not allowed or evidence.day <= stopped or not evidence.independently_qualified:
            raise ValueError("RISK31_RECOVERY_RECEIPT")
        checks.append(dict(previous_pause_day=stopped, day=evidence.day, ended_at=evidence.bar_end,
                           checked_at=evidence.known_at, approved_recheck=allowed,
                           source_identity=evidence.source_identity))
    if len(checks) != len(recovery_checks):
        raise ValueError("RISK31_RECOVERY_COUNT_DRIFT")
    if prior.projection(original.account) != projection:
        raise ValueError("RISK31_ORIGINAL_LEDGER_DRIFT")
    return dict(candidates=rows, original_requests=sum("request_id" in row for row in original.candidates),
                original_accepted=sum(row["original_action"] == "RESEARCH_OPEN_QUEUED" for row in rows),
                original_fills=len(original.account.fills), original_closed_rounds=len(settled),
                original_ledger_sha256=payload_hash(projection), pauses=original.pauses,
                original_recovery_checks=len(recovery_checks),
                original_recovery_receipts=checks,
                original_recoveries=[dict(at=row["at"], trading_day=row["day"], opening_result=row["result"])
                                     for row in original.candidates if row["recovery_rechecked"]],
                account_daily_risk=original.account.day_loss_triggers,
                original_account_still_paused=dict(original.account.risk.halted_products))


def _course_opening_probe(work):
    """Check the corroborated 1% price condition within the first 20 minutes only."""
    source = intraday.prior
    raw = source.DEST.read_bytes()
    if sha256(raw).hexdigest() != source.IDENTITY:
        raise ValueError("RISK31_TURNOVER_SOURCE_DRIFT")
    buckets = {"first15": Counter(), "after15_through20": Counter()}
    examples, day_hits = [], {"first15": set(), "after15_through20": set()}
    for day, saved in zip(work.openings, json.loads(raw), strict=True):
        if saved["day"] != str(day):
            raise ValueError("RISK31_OPENING_DAY_DRIFT")
        rows, amounts = work.by_day[day][:20], saved["amounts"][:20]
        cumulative, previous = turnover.Turnover(), None
        first_session = rows[0].execution.bar.session_open_at
        for index, (row, amount) in enumerate(zip(rows, map(Decimal, amounts), strict=True), 1):
            bar, terms = row.execution.bar, row.execution.facts
            if bar.session_open_at != first_session or bar.bar_end != first_session + index * intraday.MINUTE:
                raise ValueError("RISK31_OPENING_SESSION_CLOCK")
            cumulative, _ = cumulative.observe(low=bar.low, high=bar.high, amount=amount, volume=bar.volume,
                                               multiplier=terms.multiplier)
            vwap = cumulative.verified_average
            key = "first15" if index <= 15 else "after15_through20"
            buckets[key]["minutes"] += 1
            if vwap is not None:
                buckets[key]["verified_vwap"] += 1
                exceeds = bar.close >= vwap * ONE_PERCENT
                flat_or_falling = previous is not None and vwap <= previous
                buckets[key]["at_least_1pct_above"] += exceeds
                buckets[key]["also_nonrising_vwap_comparison"] += exceeds and flat_or_falling
                if exceeds:
                    day_hits[key].add(day)
                    examples.append(dict(day=day, minute=index, at=bar.bar_end, close=bar.close, vwap=vwap,
                                         previous_vwap=previous, nonrising_vwap_comparison=flat_or_falling,
                                         source_identity=bar.source_identity))
            previous = vwap
    return dict(verified_source=source.IDENTITY, diagnostics=buckets, hits_by_day={k: len(v) for k, v in day_hits.items()},
                qualifying_price_examples=examples, vwap_nonrising_is_diagnostic=True,
                forced_entry_or_exit=None)


def replay():
    work = OpeningRangeReplay()
    _, _, warm, frames, _ = work.data
    rows, counts = [], Counter()
    for frequency, at, point in risk30._crosses(warm, frames):
        side = "LONG" if point.cross == "GOLDEN" else "SHORT"
        historical = work.review(at, side=side, frequency=frequency)
        now = work.review(at, side=side, frequency=frequency, historical=False)
        counts[f"historical:{historical.reason}"] += 1
        counts[f"current:{now.reason}"] += 1
        rows.append(dict(at=at, frequency=frequency, side=side, historical=asdict(historical),
                         current=asdict(now), raw_cross_only=True))
    examples = []
    for anchor in work.anchors:
        at = anchor.observed_at
        examples.append(dict(anchor=asdict(anchor), point_in_time=asdict(work.review(at, side="LONG", frequency="15m")),
                             current_holdout=asdict(work.review(at, side="LONG", frequency="15m", historical=False)),
                             fitted_only=asdict(work.review(at, side="LONG", frequency="15m",
                                                              historical=False, in_sample=True))))
    return _wire(dict(policy=rules.POLICY, answer_sha256=work.answer_sha, answers=work.answers,
                      sources=work.data[-1], audited_days=len(work.openings), counts=counts,
                      historical_ledger_contrast=_opening_contrast(work), observations=rows, examples=examples,
                      course_opening_probe=_course_opening_probe(work),
                      replay_basis="P17_REPLAYED_FROM_REVIEW15_IN_BOTH_COLUMNS",
                      research_only=True, independent_score=None))


if __name__ == "__main__":
    print(json.dumps(replay(), ensure_ascii=False, indent=2, sort_keys=True))
