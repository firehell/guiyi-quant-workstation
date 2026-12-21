"""Audit retired TqKq first observations and compare pinned H1 prefixes to appended Canonical bars."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace

from app.htdy_execution import htdy_window_digest
from app.market_data.domain import ActualDominantTradingDayQuery, BarFrequency
from app.market_data.market_data_service import MarketDataError
from guiyi_quant.indicators.htdy_original import FUTURE_DEPENDENCY_HORIZON_BARS, compute_htdy_original
from guiyi_quant.reference_trading.htdy import CONTEXT_BARS

ROOT = Path(__file__).resolve().parents[2]
PRIVATE = Path.home() / "Library/Application Support/GuiyiQuant"
ACCOUNTS = PRIVATE / "tqkq-simulation/accounts"
FIRST = datetime.fromisoformat("2026-11-04T22:00:00+08:00")
STOP = datetime.fromisoformat("2026-11-26T15:01:00+08:00")


def archive():
    path, = ACCOUNTS.glob("*/account.sqlite")
    require_no_wal = (path.with_name("account.sqlite-wal"), path.with_name("account.sqlite-shm"))
    if any(p.exists() for p in require_no_wal):
        raise ValueError("TQKQ_ARCHIVE_NOT_CLOSED")

    def stamp():
        st = path.stat()
        return st.st_size, st.st_mtime_ns

    identity = stamp()
    signals = {}
    fills = {}
    manual = Counter()
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        for seq, raw in db.execute("""
            SELECT sequence, command_payload FROM commands
             WHERE json_extract(command_payload, '$.type') IN
             ('Signal', 'TqKqObservedSignalV1', 'TqKqClosedSignalV1', 'TqKqFill',
              'TqKqManualClosesV1', 'TqKqHistoricalManualClosesV1')
             ORDER BY sequence
        """):
            command = json.loads(raw)
            kind, fields = command["type"], command["fields"]
            if kind in {"TqKqManualClosesV1", "TqKqHistoricalManualClosesV1"}:
                manual[kind] += 1
            elif kind == "TqKqFill":
                at = datetime.fromisoformat(fields["filled_at"]["value"])
                if FIRST <= at < STOP:
                    key = fields["contract"], fields["native_trade_id"]
                    if key in fills and fields["fee"] != fills[key]:
                        raise ValueError("TQKQ_FILL_CONFLICT")
                    fills[key] = fields["fee"]
            else:
                f = fields if kind == "Signal" else fields["signal"]["fields"]
                at = datetime.fromisoformat(f["observed_at"]["value"])
                end = datetime.fromisoformat(f["bar_end"]["value"])
                previous = datetime.fromisoformat(f["previous_bar_end"]["value"])
                if not FIRST <= at < STOP:
                    continue
                if not previous < end <= at or not f["input_hash"] or not f["source_id"]:
                    raise ValueError("TQKQ_FIRST_OBSERVATION_CLOCK_OR_ID")
                key = f["source_id"], f["contract"], end
                event = dict(seq=seq, source=f["source_id"], product=f["product"].lower(),
                             contract=f["contract"], end=end, at=at, previous=previous,
                             first_seen=tuple(f["directions"]), input_hash=f["input_hash"], command=kind)
                if key in signals and any(signals[key][k] != event[k] for k in (
                    "product", "contract", "at", "previous", "first_seen", "input_hash",
                )):
                    raise ValueError("TQKQ_FIRST_OBSERVATION_CONFLICT")
                signals.setdefault(key, event)
    if stamp() != identity:
        raise ValueError("TQKQ_ARCHIVE_CHANGED")
    if len(signals) != 2035:
        raise ValueError("TQKQ_ARCHIVE_SCOPE_CHANGED")
    return list(signals.values()), {"fills_in_observation_window": len(fills),
                                    "fees_missing": sum(fee is None for fee in fills.values()),
                                    "archive_manual_commands": dict(manual)}


def outputs(rows, target_index):
    result = compute_htdy_original([r.bar_end for r in rows],
                                   *([float(getattr(r, field)) for r in rows]
                                     for field in ("open", "high", "low", "close", "volume")))
    return tuple(label for label, values in (("buy", result.buy_observation), ("sell", result.sell_observation))
                 if values[target_index])


def compare_product(market, product, events):
    result = market.query_actual_dominant_trading_days(
        ActualDominantTradingDayQuery(product, BarFrequency.H1, date(2026, 10, 20), date(2026, 12, 2)))
    rows = result.bars
    owners = [next(s.contract.upper() for s in result.resolved_contract_segments
                   if s.start_trading_day <= b.trading_day <= s.end_trading_day) for b in rows]
    positions = {r.bar_end: i for i, r in enumerate(rows)}
    comparisons, excluded = [], []
    for event in events:
        i = positions.get(event["end"])
        reason = None
        if i is None:
            reason = "CANONICAL_BAR_MISSING"
        elif owners[i] != event["contract"]:
            reason = "OWNER_CHANGED"
        elif i < CONTEXT_BARS - 1 or event["previous"] != rows[i - 1].bar_end:
            reason = "ORIGINAL_PREFIX_CLOCK_OR_LENGTH_DIFFERENT"
        # Stay within the physical segment for the future bars.
        elif i + FUTURE_DEPENDENCY_HORIZON_BARS >= len(rows):
            reason = "FUTURE_HORIZON_NOT_COVERED"
        else:
            after = i + FUTURE_DEPENDENCY_HORIZON_BARS + 1
            future_owners = owners[i:after]
            if any(c != event["contract"] for c in future_owners):
                reason = "FUTURE_HORIZON_ROLL"
        if reason:
            excluded.append({"seq": event["seq"], "reason": reason})
            continue
        start = i - CONTEXT_BARS + 1
        prefix = rows[start:i + 1]
        digest = htdy_window_digest(SimpleNamespace(bars=prefix, bar_contracts=owners[start:i + 1]))
        first_recomputed = outputs(prefix, CONTEXT_BARS - 1)
        full_recomputed = outputs(rows[start:after], CONTEXT_BARS - 1)
        comparisons.append(dict(event, canonical_input_hash=digest, exact_prefix=(digest == event["input_hash"]),
                                recomputed=first_recomputed, after_append=full_recomputed))
    return comparisons, excluded


def replay(connection, signals):
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    from app.db.readonly import readonly_transaction
    from app.db.url import normalize_database_url
    from app.market_data.catalog import MarketCatalog
    from app.market_data.market_data_service import MarketDataService
    from app.market_data.storage import CanonicalMonthlyStore
    from app.private_settings import load_private_readonly_settings

    settings, _ = load_private_readonly_settings(connection)
    root = Path(settings["GUIYI_CANONICAL_DATA_ROOT"])
    engine = create_engine(normalize_database_url(settings["DATABASE_URL"]), hide_parameters=True,
                           connect_args={"connect_timeout": 5})
    groups = defaultdict(list)
    for event in signals:
        groups[event["product"]].append(event)
    matched, excluded = [], []
    try:
        for product, events in sorted(groups.items()):
            try:
                with Session(engine, autoflush=False) as session, readonly_transaction(session):
                    market = MarketDataService(MarketCatalog(session, root), CanonicalMonthlyStore(root))
                    calculated, rejected = compare_product(market, product, events)
            except MarketDataError as error:
                rejected = [{"seq": e["seq"], "reason": error.code} for e in events]
                calculated = []
            matched.extend(calculated)
            excluded.extend(rejected)
    finally:
        engine.dispose()
    if len(matched) + len(excluded) != len(signals):
        raise ValueError("TQKQ_COMPARISON_COVERAGE")
    return matched, excluded


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--market", action="store_true", help="read Canonical in transaction READ ONLY")
    args = parser.parse_args()
    signals, account = archive()
    scope = {p.lower() for p in (ROOT / "data/universe/active_products.txt").read_text().split()}
    first_seen = Counter("+".join(e["first_seen"]) or "none" for e in signals)
    result = {
        "observations": len(signals), "products": len({e["product"] for e in signals}),
        "first_seen": first_seen, "first_seen_active": Counter(
            "+".join(e["first_seen"]) or "none" for e in signals if e["product"] in scope),
        "first_observed": min(e["at"] for e in signals), "last_observed": max(e["at"] for e in signals),
        "clock_latency_max_seconds": max((e["at"] - e["end"]).total_seconds() for e in signals),
        "account": account,
    }
    if args.market:
        calculated, excluded = replay(PRIVATE / "project.env", signals)
        result.update(
            compared=len(calculated), exact_prefixes=sum(e["exact_prefix"] for e in calculated),
            excluded=Counter(e["reason"] for e in excluded),
            first_seen_vs_canonical=Counter(
                ("+".join(e["first_seen"]) or "none") + "→" + ("+".join(e["recomputed"]) or "none")
                for e in calculated),
            canonical_appended_changes=Counter(
                ("+".join(e["recomputed"]) or "none") + "→" + ("+".join(e["after_append"]) or "none")
                for e in calculated if e["recomputed"] != e["after_append"]),
            exact_prefix_appended_changes=sum(e["exact_prefix"] and e["recomputed"] != e["after_append"]
                                              for e in calculated),
            exact_prefix_signal_divergence=sum(e["exact_prefix"] and e["recomputed"] != e["first_seen"]
                                              for e in calculated),
            details=calculated, exclusions=excluded,
        )
    print(json.dumps(result, default=str, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
