"""Describe closed Plus trades against the completed daily and weekly Newow states at BUILD."""
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import Decimal
from functools import lru_cache
import re

from sqlalchemy.orm import sessionmaker

from app.db.readonly import readonly_transaction
from app.market_data.composition import build_market_data_service
from app.market_data.market_data_service import MarketDataError
from app.reference_trading.historical_refresh import canonical_newow_history_identity
from app.reference_trading.snapshot_observations import observed_snapshots
from app.reference_trading.query import HistoricalReferenceQuery, QueryConflict
from .inputs import ResearchError, trade_summary


def archive_features(reader, ref, product, frequency, since, through):
    frames = defaultdict(list)
    token = reader.observed_history_token(ref["stream_id"], ref["revision_id"], ref["seq"], end=through, cutoff=ref["cutoff"])
    points = reader.presentation_facts(ref["stream_id"], since=since, through=through, cutoff=ref["cutoff"],
                                       snapshot_token=token, kinds=("indicator",), max_points=8000)
    for point in points["indicator"]:
        v = point["value"]
        if (v.get("version") == "newow_bar_state_v1" and v.get("strategy") == "trend"
                and v.get("product") == product and v.get("frequency") == frequency):
            frames[str(point["trading_day"])].append({
                "contract": v["physical_contract"], "state": v["main_state"], "availability": v["availability"]["status"],
                "bar_end": v["bar_end"], "source_hash": v["source_bar_sha256"], "segment": v["segment_id"],
                "revision": ref["revision_id"], "stream_id": ref["stream_id"], "seq": ref["seq"],
                "formula_versions": point["formula_versions"], "archive_observed_at": ref["observed_at"].isoformat(),
            })
    return frames


def add_alignment(db, publication, analysis):
    config = publication["config"]
    if config["strategy_id"] != "newow_trend":
        raise ResearchError("NEWOW_TREND_RUN_REQUIRED")
    product = config["product"].lower()
    since, through = (date.fromisoformat(config[key]) for key in ("start", "end"))
    factory = sessionmaker(bind=db.get_bind())
    with readonly_transaction(db, timeout_seconds=20):
        market = build_market_data_service(db)
        # Use the prior trading week even across long exchange holidays.
        previous_week_day = market.previous_trading_day(product, since - timedelta(days=since.weekday()))
    first = previous_week_day - timedelta(days=previous_week_day.weekday())
    builds = [datetime.fromisoformat(row["signal_available_at"]) for row in publication["report"]["attempts"]
              if row.get("action") == "BUILD"]
    reader = HistoricalReferenceQuery(factory, market_scope=True)
    timelines = {}
    for freq in ("1d", "1w"):
        stream = canonical_newow_history_identity(product, "trend", freq).stream_id
        try:
            observations = observed_snapshots(factory, stream, min(builds), max(builds)) if builds else []
        except QueryConflict as exc:
            raise ResearchError(exc.code) from None
        timelines[freq] = ([r["observed_at"] for r in observations], observations)

    @lru_cache(maxsize=32)
    def snapshot_frames(freq, index):
        ref = timelines[freq][1][index]
        try:
            return archive_features(reader, ref, product, freq, first, through)
        except QueryConflict as exc:
            if exc.code in {"PRESENTATION_NOT_MATERIALIZED", "SNAPSHOT_INVALIDATED", "SNAPSHOT_NOT_FOUND"}:
                return {}
            raise ResearchError(exc.code) from None

    def rows_at(freq, endpoint_day, build_at):
        instants, _ = timelines[freq]
        index = bisect_left(instants, build_at) - 1
        if index < 0 or (index > 0 and instants[index - 1] == instants[index]):
            return None
        return snapshot_frames(freq, index).get(endpoint_day.isoformat(), [])

    with readonly_transaction(db, timeout_seconds=20):
        market = build_market_data_service(db)

        @lru_cache(maxsize=None)
        def day_clock(day):
            windows = market.session_windows(symbol=product, trading_day=day)
            return max(w.end for w in windows) + timedelta(microseconds=1)

        @lru_cache(maxsize=None)
        def previous(day):
            return market.previous_trading_day(product, day)

        @lru_cache(maxsize=None)
        def week_clock(monday, day):
            # End of this trading day is a lookup bound. Each sample independently checks knowledge time.
            return market.completed_calendar_week(symbol=product, week_monday=monday, as_of=day_clock(day))

        def feature_clocks(day, at):
            daily = day if day_clock(day) < at else previous(day)
            monday = day - timedelta(days=day.weekday())
            week = week_clock(monday, day)
            if not week or week[1] >= at:
                prior = previous(monday)
                week = week_clock(prior - timedelta(days=prior.weekday()), day)
            return {"1d": (daily, day_clock(daily)), "1w": week}

        classify(publication, analysis, rows_at, feature_clocks)


def classify(publication, analysis, rows_at, clocks):
    report = publication["report"]
    attempts = defaultdict(list)
    for row in report["attempts"]:
        if row.get("action") == "BUILD":
            attempts[row["signal_id"]].append(row)
    entries = defaultdict(list)
    for fill in report["native_fills"]:
        if fill.get("position_effect") == "OPEN":
            entries[fill["native_trade_id"]].append(fill)
    groups = defaultdict(list)
    exclusions = Counter()
    counterexamples = []
    contract = publication["config"]["contract"]
    for trade in publication["trades"]:
        if trade["status"] != "CLOSED":
            continue
        entry = entries[trade.get("native_entry_id")]
        builds = attempts[trade.get("entry_signal_id")]
        sample = {"record_type": "alignment", "trade_id": trade["trade_id"], "net_pnl": trade["net_pnl"],
                  "fees": trade.get("fees"), "contract": contract, "features": {}}
        reasons = []
        if not analysis["source"].get("cost_revision") or trade.get("fees") is None:
            reasons.append("COST_UNVERIFIED")
        if (len(builds) != 1 or len(entry) != 1 or entry[0]["signal_id"] != builds[0]["signal_id"]
                or any(r.get("contract") != contract for r in [trade, *builds, *entry])):
            reasons.append("BUILD_LINK_UNVERIFIED")
        else:
            build = builds[0]
            at = datetime.fromisoformat(build["signal_available_at"])
            if at.utcoffset() is None or not at <= datetime.fromisoformat(entry[0]["modeled_fill_at"]):
                raise ResearchError("BUILD_CLOCK_INVALID")
            sample.update(build_at=at.isoformat(), signal_id=build["signal_id"], trading_day=build["trading_day"])
            try:
                cutoffs = clocks(date.fromisoformat(build["trading_day"]), at)
            except MarketDataError as exc:
                cutoffs = {}
                reasons.append(exc.code)
            for frequency, endpoint in cutoffs.items():
                rows = rows_at(frequency, endpoint[0], at) if endpoint else []
                if rows is None:
                    reasons.append(f"{frequency}_AS_OF_REVISION_UNVERIFIED")
                    continue
                matching = [fact for fact in rows if fact["contract"] == contract]
                if rows and not matching:
                    reasons.append(f"{frequency}_CONTRACT_MISMATCH")
                    continue
                if len(matching) != 1:
                    reasons.append(f"{frequency}_FEATURE_UNVERIFIED")
                    continue
                fact = matching[0]
                if (fact["availability"] != "ready" or fact["state"] not in ("BUILD", "HOLD", "CLEAR", "FLAT")
                        or not re.fullmatch(r"[0-9a-f]{64}", fact["source_hash"] or "")
                        or datetime.fromisoformat(fact["bar_end"]) + timedelta(microseconds=1) != endpoint[1] or endpoint[1] >= at):
                    reasons.append(f"{frequency}_STATE_UNVERIFIED")
                    continue
                try:
                    archived = datetime.fromisoformat(fact["archive_observed_at"])
                    if archived.utcoffset() is None or archived >= at:
                        raise ValueError
                except (KeyError, TypeError, ValueError):
                    reasons.append(f"{frequency}_AS_OF_REVISION_UNVERIFIED")
                    continue
                sample["features"][frequency] = {**fact, "available_at": max(archived, endpoint[1]).isoformat()}
        if reasons or len(sample["features"]) != 2:
            sample.update(group="alignment_excluded", reasons=reasons)
            exclusions.update(reasons)
        else:
            aligned = all(f["state"] in ("BUILD", "HOLD") for f in sample["features"].values())
            sample["group"] = "alignment_long" if aligned else "alignment_other"
            groups[sample["group"]].append(trade)
            if aligned and Decimal(trade["net_pnl"]) < 0:
                counterexamples.append(trade["trade_id"])
        analysis["samples"].append(sample)
    used = sum(map(len, groups.values()))
    analysis["alignment"] = {"method": "newow_build_completed_dw_long_v3", "closed": analysis["trades"]["closed"],
                             "used": used, "excluded": analysis["trades"]["closed"] - used,
                             "reasons": dict(exclusions), "groups": {g: trade_summary(v) for g,v in groups.items()},
                             "knowledge_clock": "completed_session_and_archived_revision_strict_before_build",
                             "aligned_losses": counterexamples, "cost_revision": analysis["source"].get("cost_revision")}
