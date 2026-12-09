from datetime import date, time, timedelta
import os

import pytest
from redis import Redis
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

from app.market_data.live_market import RedisLiveStore
from app.market_data.market_foundation_scope import (
    bind_market_redis,
    bind_minute_source,
    formal_minute_fingerprint,
    require_bar_writer_namespace,
    require_formal_minute_binding,
    stage_empty_formal_minute_namespace,
)


DAY = date(2026, 11, 26)


@pytest.fixture
def isolated_redis():
    port = os.environ.get("GUIYI_TEST_REDIS_PORT")
    if not port:
        pytest.skip("requires disposable Redis on an explicit test port")
    assert 1024 <= int(port) <= 65535 and int(port) != 6379
    with Redis(host="127.0.0.1", port=int(port), db=12, decode_responses=True) as client:
        assert client.dbsize() == 0
        try:
            yield client
        finally:
            for key in client.scan_iter():
                client.delete(key)


def test_formal_binding_cannot_use_candidate_redis(isolated_redis, tmp_path):
    from redis.backoff import NoBackoff
    from redis.retry import Retry

    isolated = isolated_redis
    isolated_database = make_url("postgresql+psycopg://operator@127.0.0.1:55432/guiyi_market_foundation")
    bind_market_redis(isolated, tmp_path, isolated_database)
    bind_minute_source(isolated)
    port = isolated.connection_pool.connection_kwargs["port"]
    with Redis(host="127.0.0.1", port=port, db=0, decode_responses=True,
               retry=Retry(NoBackoff(), 0)) as formal:
        assert formal.dbsize() == 0
        database = make_url("postgresql+psycopg://operator@127.0.0.1:5432/guiyi_quant")
        fingerprint = formal_minute_fingerprint(formal, database, tmp_path)
        with pytest.raises(ValueError, match="MARKET_FORMAL_BINDING_INVALID"):
            require_formal_minute_binding(isolated, database, tmp_path)
        with pytest.raises(ValueError, match="MARKET_FORMAL_BINDING_UNPROVEN"):
            require_formal_minute_binding(formal, database, tmp_path)
        try:
            from app.market_data.observation_stream import ObservationStream
            from app.market_data.operational_universe import load_operational_products

            mapping = {product: f"{product.upper()}2701" for product in load_operational_products()}
            with pytest.raises(ValueError, match="MARKET_MINUTE_INITIAL_NAMESPACE_NOT_EMPTY"):
                stage_empty_formal_minute_namespace(
                    formal, database, tmp_path, day=DAY, subscriptions=mapping,
                )
            isolated.delete("live:market-foundation:binding", "live:market-foundation:source")
            assert stage_empty_formal_minute_namespace(
                formal, database, tmp_path, day=DAY, subscriptions=mapping,
            ) == fingerprint
            assert require_formal_minute_binding(formal, database, tmp_path) == fingerprint
            assert RedisLiveStore(formal).subscriptions(DAY) == mapping
            assert ObservationStream(formal, kind="source").cursor("live", DAY) == "0-0"
            assert ObservationStream(formal, kind="completed").registered_consumers() == ()
            assert not formal.exists("live:observations:registered:completed:reference")
            with pytest.raises(ValueError, match="MARKET_FOUNDATION_REDIS_BINDING_CONFLICT"):
                bind_market_redis(isolated, tmp_path, isolated_database)
            with pytest.raises(ValueError, match="MARKET_MINUTE_INITIAL_NAMESPACE_NOT_EMPTY"):
                stage_empty_formal_minute_namespace(
                    formal, database, tmp_path, day=DAY, subscriptions=mapping,
                )
            with pytest.raises(ValueError, match="MARKET_BAR_WRITER_NAMESPACE_CONFLICT"):
                require_bar_writer_namespace(formal)
            with pytest.raises(ValueError, match="MARKET_FORMAL_BINDING_UNPROVEN"):
                require_formal_minute_binding(formal, database, tmp_path / "wrong")
        finally:
            # The test uses a dedicated disposable instance and verified an empty DB.
            for key in formal.scan_iter():
                formal.delete(key)


def test_ordinary_cohort_cannot_switch_source(monkeypatch):
    from app.runtime_cohort import CohortError, apply_cohort, freeze_cohort

    monkeypatch.setenv("GUIYI_MARKET_SOURCE", "rqdata_minute")
    code = "COHORT_MARKET_SOURCE_HANDOVER_REQUIRED"
    with pytest.raises(CohortError, match=code):
        freeze_cohort(None, candidate_root=None, tag=None, commit=None)
    with pytest.raises(CohortError, match=code):
        apply_cohort(None, None)



def test_archive_revision_ignores_next_day_session():
    from sqlalchemy.orm import Session

    from app.db.base import Base
    from app.market_data.market_archive import reference_catalog_revision
    from app.models import (
        Contract, Exchange, Instrument, MainContractMap, MarketDataset, MarketPartition,
        TradingCalendar, TradingSession,
    )

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine, tables=[
        cls.__table__ for cls in (
            Exchange, Instrument, Contract, MainContractMap, MarketDataset, MarketPartition,
            TradingCalendar, TradingSession,
        )
    ])
    with Session(engine) as session:
        session.add(Exchange(code="SHFE", name="SHFE"))
        session.add(Instrument(symbol="rb", name="RB", exchange_code="SHFE", is_active=True))
        session.flush()
        session.add(TradingSession(
            exchange_code="SHFE", instrument_symbol="rb", session_name="day",
            start_time=time(9), end_time=time(15), effective_from=DAY, effective_to=DAY,
        ))
        session.commit()
        frozen = reference_catalog_revision(session, "rb", DAY, archive_scope=True)
        broad = reference_catalog_revision(session, "rb", DAY)
        session.add(TradingSession(
            exchange_code="SHFE", instrument_symbol="rb", session_name="later",
            start_time=time(9), end_time=time(15), effective_from=DAY + timedelta(days=1),
        ))
        session.commit()
        assert reference_catalog_revision(session, "rb", DAY, archive_scope=True) == frozen
        assert reference_catalog_revision(session, "rb", DAY) != broad
