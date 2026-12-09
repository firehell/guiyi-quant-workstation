"""Requested isolated Market runtime and display paths on native services."""
from datetime import timedelta
from multiprocessing import get_context

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.market_data.live_market import RedisLiveStore
from app.market_data.market_foundation_scope import bind_market_redis, bind_minute_source
from app.market_data.observation_stream import ObservationStream
from tests.data_foundation.minute_feed_fixture import MinuteTestClient, raw_minute
from app.market_data.minute_runtime import build_isolated_minute_display, open_isolated_minute_market
from tests.data_foundation.test_minute_htdy_integration import (
    CONTRACT, DAY, MINUTE, OPEN, PRODUCT, _seed_history,
    disposable_market as native_market_fixture,
)


@pytest.fixture
def disposable_market():
    yield from native_market_fixture.__wrapped__()


def _run_headless_minute_phase(database_url, schema, redis_url, canonical, quotes, *,
                             product, contract, day, opened):
    engine = create_engine(database_url).execution_options(schema_translate_map={None: schema})
    now = [opened + timedelta(seconds=max(quotes[0][0]-1, 0))]

    socket = MinuteTestClient(contract)
    try:
        with Session(engine) as session, open_isolated_minute_market(
            session=session, database_url=engine.url, redis_url=redis_url, canonical_root=canonical,
            products=(product,), client_factory=lambda: socket, clock=lambda: now[0],
        ) as market:
            market.bind_day(day)
            assert market.poll(now[0]) == (None, None)
            for offset, volume in quotes:
                observed = opened + timedelta(seconds=offset)
                now[0] = observed + timedelta(milliseconds=25)
                socket.handler(raw_minute(contract, observed, day, price=100 + volume, volume=volume))
                assert market.poll(now[0]) == (None, None)
            now[0] += timedelta(seconds=3)
            assert market.poll(now[0]) == (None, None)
    finally:
        engine.dispose()


def run_headless_process(target, *args, **kwargs):
    worker = get_context("spawn").Process(target=target, args=args, kwargs=kwargs)
    worker.start()
    try:
        worker.join(30)
        assert worker.exitcode == 0
    finally:
        if worker.is_alive():
            worker.terminate()
            worker.join(5)
        worker.close()


def test_headless_minute_process_restarts_from_durable_source(disposable_market, tmp_path, monkeypatch):
    """Run the isolated minute assembly twice with neither HTTP nor Web processes."""
    import json

    engine, redis = disposable_market
    canonical = tmp_path / "canonical"
    canonical.mkdir()
    _seed_history(engine, canonical)
    monkeypatch.setenv("GUIYI_NEWOW_REFERENCE_MODE", "market_foundation_isolated")
    monkeypatch.setenv("GUIYI_MARKET_FOUNDATION_SANDBOX", str(tmp_path))
    monkeypatch.setenv("GUIYI_CANONICAL_DATA_ROOT", str(canonical))
    schema = engine.get_execution_options()["schema_translate_map"][None]
    redis_url = f"redis://127.0.0.1:{redis.connection_pool.connection_kwargs['port']}/12"
    source = ObservationStream(redis, kind="source")
    completed = ObservationStream(redis, kind="completed")
    def start(quotes):
        run_headless_process(
            _run_headless_minute_phase, engine.url, schema, redis_url, canonical, quotes,
            product=PRODUCT, contract=CONTRACT, day=DAY, opened=OPEN,
        )

    start(((60, 3),))
    saved = redis.xrange(completed.key(DAY))
    assert len(saved) == 1
    before = source.cursor("live", DAY)
    assert before == source.tail(DAY)
    start(((240, 8),))
    rows = redis.xrange(completed.key(DAY))
    assert rows[:1] == saved
    assert len(rows) == 2
    ends = [json.loads(fields["envelope"])["data"]["bar_end"] for _, fields in rows]
    assert ends == [(OPEN + minute * MINUTE).isoformat() for minute in (1, 4)]
    after = source.cursor("live", DAY)
    assert before != after == source.tail(DAY)


def test_minute_writer_and_display_share_exact_isolated_runtime(disposable_market, tmp_path, monkeypatch):
    engine, redis = disposable_market
    canonical = tmp_path / "canonical"
    canonical.mkdir()
    _seed_history(engine, canonical)
    redis_url = f"redis://127.0.0.1:{redis.connection_pool.connection_kwargs['port']}/12"
    monkeypatch.setenv("GUIYI_NEWOW_REFERENCE_MODE", "market_foundation_isolated")
    monkeypatch.setenv("GUIYI_MARKET_FOUNDATION_SANDBOX", str(tmp_path))
    monkeypatch.setenv("GUIYI_CANONICAL_DATA_ROOT", str(canonical))
    now = [OPEN]

    socket = MinuteTestClient(CONTRACT)
    with Session(engine) as session, open_isolated_minute_market(
        session=session, database_url=engine.url, redis_url=redis_url, canonical_root=canonical,
        products=(PRODUCT,), client_factory=lambda: socket, clock=lambda: now[0],
    ) as market:
        market.bind_day(DAY)
        with pytest.raises(RuntimeError, match="LIVE_RECOVERY_BUSY"), Session(engine) as other, open_isolated_minute_market(
            session=other, database_url=engine.url, redis_url=redis_url, canonical_root=canonical,
            products=(PRODUCT,), client_factory=lambda: socket,
        ):
            pytest.fail("second writer unexpectedly acquired the namespace")

        assert market.poll(now[0]) == (None, None)
        now[0] = OPEN + MINUTE + timedelta(milliseconds=25)
        socket.handler(raw_minute(CONTRACT, OPEN + MINUTE, DAY, price=103, volume=3))
        now[0] = OPEN + MINUTE + timedelta(seconds=3)
        assert market.poll(now[0]) == (None, None)
        stream = ObservationStream(redis, kind="completed")
        assert redis.xlen(stream.key(DAY)) == 1

        app = build_isolated_minute_display(
            market, redis_url=redis_url, canonical_root=canonical,
            after_market_status_path=tmp_path / "after-market-status.json",
        )
        with TestClient(app) as client:
            response = client.get("/api/v1/market/bars/page", params={
                "series_kind": "contract", "frequency": "1m", "symbol": PRODUCT,
                "contract": CONTRACT, "limit": "500",
            })
            assert response.status_code == 200, response.json()
            bars = response.json()["bars"]
            assert len(bars) == 500 and bars[-1]["trading_day"] != DAY.isoformat()
            assert bars[-1]["source_bar_sha256"]
            assert client.post("/api/v1/broker/orders").status_code == 404
        with pytest.raises(ValueError, match="MARKET_FOUNDATION_REDIS_BINDING_CONFLICT"):
            bind_market_redis(redis, tmp_path / "different", engine.url)
    assert redis.xlen(stream.key(DAY)) == 1

    # A real day cleanup removes the overlay but intentionally preserves
    # the native observation journal and its cursor.
    RedisLiveStore(redis).cleanup_trading_day(DAY)
    following = DAY + timedelta(days=1)
    now[0] = OPEN + timedelta(days=1)
    with Session(engine) as session, open_isolated_minute_market(
        session=session, database_url=engine.url, redis_url=redis_url, canonical_root=canonical,
        products=(PRODUCT,), client_factory=lambda: MinuteTestClient(CONTRACT), clock=lambda: now[0],
        closed_cleanup_evidence=lambda day, _at: (
            {"trading_day": str(DAY), "cleanup_verified": True} if day == DAY else None
        ),
    ) as resumed:
        resumed.bind_day(following)
        assert resumed.poll(now[0]) == (None, None)
        assert resumed.feed.source_stream.registered_day("live") == following
    assert redis.xlen(stream.key(DAY)) == 1
    assert RedisLiveStore(redis).subscriptions(DAY) is None


def test_minute_source_refuses_existing_legacy_minute_cursor(disposable_market):
    _engine, redis = disposable_market
    source = ObservationStream(redis, kind="source")
    source.initialize("live", DAY, cursor="0-0")
    with pytest.raises(ValueError, match="MARKET_FOUNDATION_MINUTE_SOURCE_CONFLICT"):
        bind_minute_source(redis)
    assert source.cursor("live", DAY) == "0-0"
