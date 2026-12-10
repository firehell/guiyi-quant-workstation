"""Verify P1-08 blind seals and P1-09 shape and flow first-available prefixes."""

import argparse
import json
import sqlite3
from collections import Counter
from contextlib import closing
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from app.backtest_center.codec import digest
from guiyi_quant.compute import BarSeries, CompletedBar, SeriesIdentity
from guiyi_quant.compute.patterns import DEFAULT_PIVOT_WINDOW
from guiyi_quant.compute.price_action import strict_pivot
from guiyi_quant.luyao_intraday import FlowMinute, flow_replay
from guiyi_quant.luyao_strategy import replay

ROOT = Path(__file__).resolve().parents[2]
STORE = Path.home() / ".local/state/guiyi/backtest-center/research.sqlite3"
BLIND = {
    "7b4570b485c248bfb902a3689010583a": 12,
    "6b47030a55d4400197c93b4f6a817d4b": 12,
    "7b26c0dabb6f4556bc8061ed67dc2c73": 15,
}
PAIRED = {"d2fe3134cd994aa68bb0bec45c0f8022": 7, "267dd35d6d8d4d91a681cb829920d523": 16}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def confirmed_pivots(bars, index, depth):
    if index < 2 * depth:
        return []
    center = index - depth
    before, after = bars[center - depth:center], bars[center + 1:index + 1]
    pivots = [
        {"i": center, "confirmed_i": index, "side": field, "price": Decimal(bars[center][key])}
        for key, field in (("h", "high"), ("l", "low"))
        if strict_pivot(Decimal(bars[center][key]), [Decimal(x[key]) for x in before],
                        [Decimal(x[key]) for x in after], high=key == "h")
    ]
    return pivots if len(pivots) == 1 else []


def check_first_possible(series):
    full = replay(series, as_of=series.bars[-1].available_at)
    position = {b.bar_end: i for i, b in enumerate(series.bars)}
    indices = {position[s.bar_end] for s in full}
    cuts = indices | {i - 1 for i in indices if i > 0} | {0, len(series.bars) - 1}
    for i in sorted(cuts):
        prefix = replace(series, bars=series.bars[:i + 1])
        cutoff = prefix.bars[-1].available_at
        require(replay(prefix, as_of=cutoff) == tuple(s for s in full if s.available_at <= cutoff),
                "SHAPE_PREFIX_DRIFT")
    for s in full:
        require(s.bar_end <= s.confirmed_at <= s.available_at, "SHAPE_FIRST_AVAILABLE_CLOCK")
    return full, len(cuts)


def check_packet(packet, window, contract):
    # These packets intentionally anonymize bar clocks. The clock below is a
    # monotonic coordinate for replaying the real OHLC sequence, never an event timestamp.
    number = len(packet["bars"])
    require([x["i"] for x in packet["bars"]] == list(range(number)), "SHAPE_ARCHIVE_INDEX")
    identity = SeriesIdentity(window["product"], contract, contract, "30m", packet["source_digest"])
    origin = datetime(2000, 1, 1, tzinfo=UTC)
    bars = []
    for i, row in enumerate(packet["bars"]):
        at = origin + timedelta(minutes=30 * i)
        bars.append(CompletedBar(contract, contract, at.date(), "prefix-order", at, at, at,
                                 *map(float, (row[k] for k in ("o", "h", "l", "c", "v"))), "VALID"))
    time_to_index = {b.bar_end: i for i, b in enumerate(bars)}
    events, checked = check_first_possible(BarSeries(identity, tuple(bars)))
    actual = [(time_to_index[s.bar_end], s.kind, s.trigger, s.side, s.boundary_price) for s in events]
    expected = [(s["i"], s["kind"], s["trigger"], s["side"], Decimal(s["level"])) for s in packet["observations"]]
    require(actual == expected, "SHAPE_ARCHIVE_REPRODUCTION")
    pivots = [p for i in range(number) for p in confirmed_pivots(packet["bars"], i, DEFAULT_PIVOT_WINDOW)]
    require(pivots == [dict(p, price=Decimal(p["price"])) for p in packet["pivots"]], "PIVOT_ARCHIVE_REPRODUCTION")

    minutes = []
    for i, row in enumerate(packet.get("minute_bars", ())):
        require(row["i"] == i, "FLOW_ARCHIVE_INDEX")
        at = origin + timedelta(minutes=i)
        no_trade = all(Decimal(row[k]) == 0 for k in ("o", "h", "l", "c", "v"))
        minutes.append(FlowMinute(contract, str(row["session"]), at, at, Decimal(row["h"]),
                                  Decimal(row["l"]), Decimal(row["c"]), Decimal(row["v"]),
                                  Decimal(row["oi"]) if row.get("oi") is not None else None, no_trade))
    all_flows = flow_replay(minutes, contract=contract, as_of=minutes[-1].bar_end) if minutes else ()
    flow_positions = {m.bar_end: i for i, m in enumerate(minutes)}
    flow_indices = {flow_positions[o.bar_end] for o in all_flows}
    flow_cuts = flow_indices | {i - 1 for i in flow_indices if i > 0}
    for i in sorted(flow_cuts):
        cutoff = minutes[i].bar_end
        prefix = flow_replay(minutes[:i + 1], contract=contract, as_of=cutoff)
        require(prefix == tuple(o for o in all_flows if o.available_at <= cutoff), "FLOW_PREFIX_DRIFT")
    flow_signatures = [(flow_positions[o.bar_end], o.side, o.close, o.volume, o.open_interest_change) for o in all_flows]
    expected_flows = [(o["i"], o["side"], Decimal(o["close"]), Decimal(o["volume"]), Decimal(o["oi_change"]))
                      for o in packet.get("flow_observations", ())]
    require(flow_signatures == expected_flows, "FLOW_ARCHIVE_REPRODUCTION")
    return Counter(bars=number, events=len(events), checked_prefixes=checked, pivots=len(pivots),
                   minutes=len(minutes), flow_events=len(all_flows), flow_prefixes=len(flow_cuts))


def checked_json(raw, hash_):
    value = json.loads(raw)
    require(digest(value) == hash_, "BLIND_ARCHIVE_DIGEST")
    return value


def verify_study(db, table, study, count):
    row = db.execute(f"SELECT * FROM {table} WHERE study_id=?", (study,)).fetchone()
    windows = json.loads(row["windows"])
    result = checked_json(row["result"], row["result_digest"])
    reveal = datetime.fromisoformat(row["revealed_at"])
    paired = table == "bt_luyao_pairs"
    review_table = "bt_luyao_pair_reviews" if paired else "bt_luyao_blind_reviews"
    reviews = db.execute(f"SELECT * FROM {review_table} WHERE study_id=?", (study,)).fetchall()
    require(len(reviews) == (4 if paired else 2), "BLIND_REVIEW_COUNT")
    decisions = {}
    for r in reviews:
        labels = checked_json(r["labels"], r["label_digest"])
        locked = datetime.fromisoformat(r["locked_at"])
        require(len(labels) == count and locked <= reveal, "BLIND_LOCK_CLOCK")
        stage = r["stage"] if paired else "blind"
        decisions[stage, r["reviewer"]] = locked, {x["case_id"]: x for x in labels}
    if paired:
        require(digest([windows, json.loads(row["audit"])]) == row["selection_digest"], "PAIR_SELECTION_IDENTITY")
        require(max(decisions["trigger", side][0] for side in ("A", "B"))
                <= min(decisions["close", side][0] for side in ("A", "B")), "PAIR_STAGE_CLOCK")

    name, digest_key = ("trigger_packets", "trigger_digest") if paired else ("prefixes", "prefix_digest")
    packets = checked_json(row[name], row[digest_key])
    closing_packets = checked_json(row["close_packets"], row["close_digest"]) if paired else ()
    checks, cases = Counter(), []
    require(len(windows) == len(packets) == len(result["cases"]) == count, "BLIND_CASE_COUNT")
    for i, (packet, window, case) in enumerate(zip(packets, windows, result["cases"], strict=True)):
        case_id = packet["case_id"]
        require(case_id == case["case_id"], "BLIND_CASE_IDENTITY")
        cutoff = datetime.fromisoformat(window["cutoff"])
        if paired:
            trigger = datetime.fromisoformat(window["trigger_at"])
            require(trigger < cutoff and all(
                trigger <= decisions["trigger", side][0] and cutoff <= decisions["close", side][0]
                for side in ("A", "B")
            ), "PAIR_TRIGGER_CUTOFF_CLOCK")
            old, new = packet, closing_packets[i]
            require(old["case_id"] == new["case_id"] and old["bars"] == new["bars"][:len(old["bars"])]
                    and old["minute_bars"] == new["minute_bars"][:len(old["minute_bars"])], "PAIR_PACKET_PREFIX")
        else:
            require(all(cutoff <= decisions["blind", side][0] for side in ("A", "B")), "BLIND_CUTOFF_LOCK_CLOCK")
            future_bars = case.get("future_bars", ())
            require(all(datetime.fromisoformat(b["at"]) > cutoff for b in future_bars), "BLIND_FUTURE_BEFORE_LOCKED_CUTOFF")
            checks[f'outcome_{case["status"]}'] += 1
        checks.update(check_packet(packet, window, case["contract"]))
        if paired:
            close_checks = check_packet(closing_packets[i], window, case["contract"])
            checks.update({f"close_{k}": v for k, v in close_checks.items()})
        stage = "trigger" if paired else "blind"
        a, b = (decisions[stage, side][1][case_id] for side in ("A", "B"))
        checks.update(both_take=bool(a["take"] and b["take"]),
                      only_one_takes=bool(a["take"] != b["take"]),
                      both_skip=not a["take"] and not b["take"],
                      directions_agree=a["direction"] == b["direction"])
        cases.append({"case_id": case_id, "contract": case["contract"], "cutoff": window["cutoff"],
                      "trigger_at": window.get("trigger_at"), "status": case.get("status"),
                      "observations": len(packet["observations"]), "flows": len(packet.get("flow_observations", ()))})
    return {"study": study, "cases": count, "result_digest": row["result_digest"], "checks": checks, "details": cases}


def archive():
    def stamp():
        require(not STORE.with_name(STORE.name + "-wal").exists(), "BLIND_DATABASE_UNCHECKPOINTED")
        st = STORE.stat()
        return st.st_size, st.st_mtime_ns

    initial = stamp()
    with closing(sqlite3.connect(STORE.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        results = []
        for table, studies in (("bt_luyao_blind", BLIND), ("bt_luyao_pairs", PAIRED)):
            for study, count in studies.items():
                try:
                    results.append(verify_study(db, table, study, count))
                except (ValueError, KeyError) as error:
                    results.append({"study": study, "blocked": str(error)})
    require(stamp() == initial, "BLIND_DATABASE_CHANGED")
    return results


def verify_market_samples():
    from hashlib import sha256

    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.actual_dominant_research import ActualDominantResearchSegmentLoader
    from app.market_data.catalog import MarketCatalog
    from app.market_data.domain import BarFrequency, ContractTradingDayQuery, canonical_bar_source_sha256
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    path = Path.home() / "Library/Application Support/GuiyiQuant/project.env"
    settings, _ = load_private_readonly_settings(path)
    root = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
    engine = create_engine(normalize_database_url(settings["DATABASE_URL"]), hide_parameters=True,
                           connect_args={"connect_timeout": 5})
    source = ROOT / "services/quant-api/app/strategy_center/luyao_samples.json"
    results = []
    try:
        with Session(engine, autoflush=False) as session, readonly_transaction(session):
            market = MarketDataService(MarketCatalog(session, root), CanonicalMonthlyStore(root))
            loader = ActualDominantResearchSegmentLoader(market)
            for study in json.loads(source.read_text()):
                for segment in study["segments"]:
                    sample = segment["source"]
                    product, contract, segment_id = (sample[k] for k in ("product", "physical_contract", "segment_id"))
                    since = date.fromisoformat(segment_id.split(":")[-1])
                    through = date.fromisoformat(study["through"])
                    candles = market.query_contract_trading_days(
                        ContractTradingDayQuery(product, contract, BarFrequency.M30, since, through)).bars
                    start, end = (datetime.fromisoformat(segment[k]) for k in ("first_bar_end", "last_bar_end"))
                    candles = tuple(b for b in candles if start <= b.bar_end <= end)
                    raw_hash = sha256()
                    bars = []
                    clocks = loader.sessions(symbol=product, trading_days=tuple(sorted({b.trading_day for b in candles})))
                    for b in candles:
                        times = [s for s in clocks[b.trading_day] if s.start < b.bar_end <= s.end]
                        require(len(times) == 1, "COURSE_SAMPLE_SESSION")
                        values = (b.open, b.high, b.low, b.close, b.volume)
                        bars.append(CompletedBar(contract, segment_id, b.trading_day, times[0].start.isoformat(),
                                                 b.bar_end, b.bar_end, b.bar_end, *map(float, values), "VALID"))
                        raw_hash.update(bytes.fromhex(canonical_bar_source_sha256(b)))
                    require(len(bars) == segment["bars"] and raw_hash.hexdigest() == sample["source_revision"],
                            f"COURSE_SAMPLE_SOURCE_CHANGED:{contract}")
                    series = BarSeries(SeriesIdentity(**sample), tuple(bars))
                    full, prefixes = check_first_possible(series)
                    trading_days = {b.bar_end: b.trading_day for b in candles}
                    evaluation_start = date.fromisoformat(study["since"])
                    events = [s for s in full if trading_days[s.bar_end] >= evaluation_start]
                    observed = [(s.kind, s.trigger, s.side, s.pattern_id, s.bar_end.isoformat(),
                                 s.confirmed_at.isoformat(), s.available_at.isoformat(), s.input_prefix_digest) for s in events]
                    fields = ("kind", "trigger", "side", "pattern_id", "bar_end", "confirmed_at", "available_at",
                              "input_prefix_digest")
                    require(observed == [tuple(s[k] for k in fields) for s in segment["setups"]], "COURSE_SAMPLE_EVENTS")
                    results.append({"contract": contract, "bars": len(bars), "prefixes": prefixes,
                                    "events": [{"kind": s.kind, "trigger": s.trigger, "side": s.side,
                                                "bar_end": s.bar_end, "confirmed_at": s.confirmed_at,
                                                "available_at": s.available_at} for s in events]})
    finally:
        engine.dispose()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", action="store_true", help="verify source clocks using the four Canonical samples")
    args = parser.parse_args()
    result = {"studies": archive()}
    if args.market:
        result["course_samples"] = verify_market_samples()
    print(json.dumps(result, default=str, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
