"""One-shot, read-only Market diagnostic. Never marks observations consumed or sends orders."""
from argparse import ArgumentParser
from contextlib import ExitStack
from datetime import UTC, date, datetime
import json
from pathlib import Path
import re

from redis import Redis
from sqlalchemy import create_engine, make_url
from sqlalchemy.orm import Session

from app.compute_runtime.owned_live import verify_minute_original
from app.db.readonly import readonly_transaction
from app.db.url import normalize_database_url
from app.htdy_execution import htdy_window_digest
from app.market_data.catalog import MarketCatalog
from app.market_data.domain import BarFrequency, SeriesKind, SeriesPageQuery
from app.market_data.htdy_observation import HtdyOriginalEvaluator, HtdyEvaluationError
from app.market_data.live_market import RedisLiveStore
from app.market_data.market_data_service import MarketDataService
from app.market_data.market_foundation_scope import FormalMarketReadRedis
from app.market_data.market_phase import MarketPhaseResolver
from app.market_data.market_read_service import MarketReadService, MarketReadWindowError
from app.market_data.observation_stream import DAILY_LIMIT, ObservationEnvelope, ObservationStream, _text
from app.market_data.operational_universe import load_operational_products
from app.market_data.storage import CanonicalMonthlyStore
from app.private_settings import read_private_settings_content, runtime_dependency_settings
from app.runtime_handover import runtime_directory
from app.subing_model.pipeline import bar
from guiyi_quant.htdy_paper import frequencies, Observation, require


def observe(reader, stream, group, event, *, day, symbol, as_of):
    """Allow only the verified original endpoint and its authoritative 32-bar prefix."""
    period = frequencies(group)[symbol]
    require(stream.read_original(day, event.observation_id) == event, "PAPER_ORIGINAL_MISMATCH")
    contract = event.data["contract"]
    end = verify_minute_original(event, symbol, contract, period, day)
    require(event.confirmed_at <= as_of, "PAPER_FUTURE_CONFIRMATION")
    query = SeriesPageQuery(SeriesKind.ACTUAL_DOMINANT, symbol, BarFrequency(period), limit=32)
    window = reader.bars_until(query, trading_day=day, end=end, limit=32)
    require(window.notification_eligible and window.trading_day == day and window.contract == contract
            and window.symbol.lower() == symbol and window.frequency == period and window.cutoff == end
            and len(window.bars) == 32 and window.bars[-1] == bar(event.data), "PAPER_WINDOW_MISMATCH")
    candidates = HtdyOriginalEvaluator().evaluate_candidates(reader, window)
    return Observation(group, event.observation_id, htdy_window_digest(window), contract, period,
                       day, end, event.confirmed_at, as_of, candidates[0].observation_types if candidates else ())


def probe(day, group):
    content = read_private_settings_content(runtime_directory() / "market-minute.env")
    require(b"# guiyi-market-source: rqdata_minute" in content.splitlines(), "PAPER_SOURCE_UNBOUND")
    cfg = runtime_dependency_settings(content)
    database = make_url(normalize_database_url(cfg["DATABASE_URL"]))
    root = Path(cfg["GUIYI_CANONICAL_DATA_ROOT"])
    scope = frequencies(group)
    with ExitStack() as stack:
        engine = create_engine(database, connect_args={"connect_timeout": 5})
        stack.callback(engine.dispose)
        redis = Redis.from_url(cfg["REDIS_URL"], socket_connect_timeout=5, socket_timeout=5)
        stack.callback(redis.close)
        store = FormalMarketReadRedis(redis, database, root)
        stream = ObservationStream(store, kind="completed")
        rows = store.xrange(stream.key(day), count=DAILY_LIMIT + 1)
        require(len(rows) <= DAILY_LIMIT, "PAPER_TOO_MANY_OBSERVATIONS")
        now = datetime.now(UTC)
        latest = {}
        for key, fields in rows:
            event = ObservationEnvelope.from_json(fields.get(b"envelope", fields.get("envelope")), stream_id=_text(key))
            parts = event.channel.split(":")
            if len(parts) == 4 and parts[:2] == ["live", "bar"] and scope.get(parts[2]) == parts[3]:
                latest[parts[2]] = event
        results = []
        for symbol, period in scope.items():
            row = dict(product=symbol, period=period, status="NO_ORIGINAL_IN_STREAM")
            results.append(row)
            if symbol not in latest:
                continue
            event = latest[symbol]
            row.update(source_id=event.observation_id, confirmed_at=str(event.confirmed_at))
            try:
                with Session(engine, autoflush=False) as db, readonly_transaction(db, timeout_seconds=8):
                    reader = MarketReadService(
                        market_data=MarketDataService(MarketCatalog(db, root), CanonicalMonthlyStore(root)),
                        phase_resolver=MarketPhaseResolver(db), operational_products=load_operational_products(),
                        live_store=RedisLiveStore(store),
                    )
                    signal = observe(reader, stream, group, event, day=day, symbol=symbol, as_of=now)
                    row.update(status="WINDOW_VERIFIED", input_sha256=signal.window_digest,
                               directions=signal.directions, end=signal.end.isoformat(),
                               confirmed_at=signal.confirmed.isoformat())
            except (ValueError, HtdyEvaluationError, MarketReadWindowError) as error:
                code = str(error)
                row.update(status=code if re.fullmatch(r"(?:PAPER|MARKET_READ|ALERT|COMPUTE)_[A-Z_]+", code)
                           else "WINDOW_UNPROVEN")
    return dict(mode="READ_ONLY_WINDOW_DIAGNOSTIC", account_enabled=False, group=group,
                day=day.isoformat(), observed_at=now.isoformat(), rows=results)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--day", required=True, type=date.fromisoformat)
    parser.add_argument("--group", choices=("A", "B"), default="B")
    args = parser.parse_args()
    try:
        print(json.dumps(probe(args.day, args.group), ensure_ascii=False))
    except Exception:
        raise SystemExit("PAPER_DIAGNOSTIC_UNAVAILABLE") from None
